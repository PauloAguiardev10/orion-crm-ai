param(
    [string]$Psql = 'psql',
    [int]$Port = 55462
)

$ErrorActionPreference = 'Stop'
$database = 'orion_teste_transferencia_' + [Guid]::NewGuid().ToString('N')
$local = @('-X', '-h', '127.0.0.1', '-p', "$Port", '-U', 'postgres', '-v', 'ON_ERROR_STOP=1')
$script = Join-Path $PSScriptRoot '../scripts/transferir_waha_forway.sql'

function Invoke-Postgres {
    param([string[]]$Arguments, [string]$ExpectedFailure)
    $ErrorActionPreference = 'Continue'
    $output = @(& $Psql @local @Arguments 2>&1 | ForEach-Object { "$_" })
    if ($ExpectedFailure) {
        if ($LASTEXITCODE -eq 0 -or ($output -join "`n") -notmatch $ExpectedFailure) {
            throw ($output -join "`n")
        }
    } elseif ($LASTEXITCODE -ne 0) {
        throw ($output -join "`n")
    }
    $output | Write-Host
}

function Sql([string]$Statement) {
    Invoke-Postgres -Arguments @('-d', $database, '-c', $Statement)
}

function Transfer([string]$Action, [string]$ExpectedFailure) {
    Invoke-Postgres -Arguments @('-d', $database, '-v', "acao=$Action", '-f', $script) -ExpectedFailure $ExpectedFailure
}

Invoke-Postgres -Arguments @('-d', 'postgres', '-c', "CREATE DATABASE $database")
Invoke-Postgres -Arguments @('-d', $database, '-f', (Join-Path $PSScriptRoot 'transferir_waha_forway_fixture.sql'))
Transfer 'transferir' 'Suspenda'
Transfer 'suspender_b'
Sql "UPDATE waha_capacidade SET conexao_id = NULL WHERE conexao_id = 6"
Transfer 'transferir' 'Reserva de origem'
Sql "UPDATE waha_capacidade SET conexao_id = 6 WHERE sessao_crm LIKE '%piloto_b%'"
Sql "CREATE TABLE dependencia_composta (empresa_id int, conexao_id int, FOREIGN KEY (empresa_id, conexao_id) REFERENCES conexoes_canais (empresa_id, id) ON DELETE CASCADE)"
Sql "INSERT INTO dependencia_composta VALUES (1, 7)"
Transfer 'transferir' 'dependencia_composta'
Sql "SELECT exigir((SELECT count(*) = 1 FROM dependencia_composta), 'cascade executado'); DELETE FROM dependencia_composta"
Sql "INSERT INTO central_eventos_mensagem_pendentes VALUES (6)"
Transfer 'transferir' 'Trabalho pendente'
Sql "DELETE FROM central_eventos_mensagem_pendentes; INSERT INTO central_ack_pendente VALUES (6, 'orion-waha:piloto_b:default')"
Transfer 'transferir' 'Trabalho pendente'
Sql "DELETE FROM central_ack_pendente; UPDATE central_sync_midias SET concluido = false"
Transfer 'transferir' 'Trabalho pendente'
Sql "UPDATE central_sync_midias SET concluido = true"

# Falha depois de trocar capacidade e antes de concluir: tudo deve voltar.
Sql 'CREATE FUNCTION falhar() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION ''falha intermediaria''; END $$; CREATE TRIGGER falha BEFORE DELETE ON conexoes_canais FOR EACH ROW EXECUTE FUNCTION falhar()'
Transfer 'transferir' 'falha intermediaria'
Sql "SELECT exigir((SELECT conexao_id = 6 FROM waha_capacidade WHERE sessao_crm LIKE '%piloto_b%'), 'reserva B perdida'), exigir((SELECT conexao_id = 7 FROM waha_capacidade WHERE sessao_crm LIKE '%piloto_a%'), 'reserva A mudou'); DROP TRIGGER falha ON conexoes_canais"

# Durante a transação real, pausa após a atualização de A e tenta alocar do outro cliente.
Sql 'CREATE FUNCTION aguardar() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(3); RETURN OLD; END $$; CREATE TRIGGER pausa BEFORE DELETE ON conexoes_canais FOR EACH ROW EXECUTE FUNCTION aguardar()'
$job = Start-Job -ArgumentList $Psql,$Port,$database,$script -ScriptBlock {
    param($Bin,$TestPort,$Db,$File)
    & $Bin -X -h 127.0.0.1 -p $TestPort -U postgres -d $Db -v acao=transferir -f $File 2>&1 |
        ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw 'Transferência concorrente falhou' }
}
$waiting = $false
for ($i = 0; $i -lt 50; $i++) {
    $active = & $Psql @local -d $database -Atc "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname = current_database() AND wait_event = 'PgSleep')"
    if ($active -eq 't') { $waiting = $true; break }
    Start-Sleep -Milliseconds 100
}
if (-not $waiting) { throw 'A transferência não chegou à etapa concorrente' }
Sql "BEGIN; SELECT 1 FROM empresas WHERE id = 2 FOR UPDATE; SELECT exigir(NOT EXISTS (SELECT FROM waha_capacidade WHERE conexao_id IS NULL AND sessao_crm LIKE '%piloto_a%' FOR UPDATE SKIP LOCKED), 'piloto A disponivel durante a troca'); COMMIT;"
Receive-Job $job -Wait -AutoRemoveJob
Sql @'
SELECT exigir(NOT EXISTS (SELECT FROM conexoes_canais WHERE id = 7), '#7 ainda existe'),
       exigir(NOT EXISTS (SELECT FROM waha_capacidade WHERE sessao_crm LIKE '%piloto_b%'), 'B disponivel'),
       exigir((SELECT conexao_id = 6 FROM waha_capacidade WHERE sessao_crm LIKE '%piloto_a%'), 'A sem reserva #6'),
       exigir((SELECT empresa_id = 1 AND especialista_id = 6 AND operacao_suspensa
                  AND pareamento_waha_pendente AND NOT sofia_ativa FROM conexoes_canais WHERE id = 6), 'identidade alterada'),
       exigir((SELECT empresa_id = 2 AND NOT operacao_suspensa FROM conexoes_canais WHERE id = 8), 'outra empresa mudou'),
       exigir((SELECT sofia_institucional AND sofia_ativa FROM conexoes_canais WHERE id = 9), 'institucional mudou'),
       exigir((SELECT executar_em = 'infinity' FROM central_sync_noweb WHERE conexao_id = 6), 'cursor NOWEB ficou ativo'),
       exigir(evento_simulado('orion-waha:piloto_b:default') IS NULL, 'evento atrasado B'),
       exigir(evento_simulado('orion-waha:piloto_a:default') IS NULL, 'A entrou antes da confirmacao');
UPDATE waha_simulada SET estado = 'WORKING', numero = '+15550000007' WHERE alias LIKE '%piloto_a%';
SELECT exigir(NOT confirmar_simulado('orion-waha:piloto_a:default'), 'numero divergente aceito');
UPDATE waha_simulada SET estado = 'WORKING', numero = '+15550000006' WHERE alias LIKE '%piloto_a%';
SELECT exigir(confirmar_simulado('orion-waha:piloto_a:default'), 'numero autorizado recusado');
SELECT exigir(evento_simulado('orion-waha:piloto_a:default') = 6, 'A nao roteado para #6'),
       exigir(evento_simulado('orion-waha:piloto_b:default') IS NULL, 'evento atrasado B atribuido');
INSERT INTO mensagens (id, empresa_id, conexao_canal_id, conversa_id, sessao_waha, mensagem_id_waha)
VALUES (601, 1, 6, 60, 'orion-waha:piloto_a:default', 'false_15550000100@c.us_Y');
'@
Transfer 'suspender_a'
Sql "INSERT INTO waha_capacidade VALUES ('orion-waha:piloto_b:default', NULL)"
Transfer 'reverter' 'Piloto B ocupado'
Sql "DELETE FROM waha_capacidade WHERE sessao_crm LIKE '%piloto_b%'"
Transfer 'reverter'
Sql @'
SELECT exigir(NOT confirmar_simulado('orion-waha:piloto_a:default'), 'A confirmou depois da reversao'),
       exigir(confirmar_simulado('orion-waha:piloto_b:default'), 'B nao confirmou');
SELECT exigir(evento_simulado('orion-waha:piloto_a:default') IS NULL, 'evento atrasado A atribuido'),
       exigir(evento_simulado('orion-waha:piloto_b:default') = 6, 'B nao roteado para #6'),
       exigir((SELECT numero_e164 = '+15550000006' FROM waha_numeros_verificados WHERE conexao_id = 6), 'numero alterado'),
       exigir((SELECT count(*) = 2 FROM mensagens WHERE conexao_canal_id = 6), 'historico nao preservado'),
       exigir((SELECT mensagem_id_waha = 'false_15550000100@s.whatsapp.net_X'
                   AND status_envio = 'lida_waha' AND midia_url = 'midia-fixture'
               FROM mensagens WHERE id = 600), 'mensagem original mudou'),
       exigir((SELECT sessao_waha = 'orion-waha:piloto_a:default' FROM mensagens WHERE id = 601), 'origem WEBJS perdida'),
       exigir((SELECT cursor->>'posicao' = '123' AND executar_em <> 'infinity'
               FROM central_sync_noweb WHERE conexao_id = 6), 'cursor alterado ou inativo');
'@
Write-Host "Cenários concluídos no banco temporário $database"
