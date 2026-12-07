from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from components.sidebar import resolver_caminho_logo
from services.empresa_contexto_service import obter_empresa_por_id
from services.followup_configuracoes_service import validar_acesso_configuracoes_followup


def marca_relatorio(acesso):
    validar_acesso_configuracoes_followup(**acesso)
    empresa_id = acesso["empresa_id"]
    empresa = obter_empresa_por_id(empresa_id)
    if not empresa:
        raise PermissionError("Empresa ativa indisponível.")
    caminho = resolver_caminho_logo(empresa["logo_path"])
    if caminho:
        assets = Path(__file__).resolve().parents[1] / "assets"
        arquivo = Path(caminho).resolve()
        uploads = assets / "logos"
        permitido = arquivo.parent == assets or (arquivo.parent == uploads and arquivo.stem == f"empresa_{empresa_id}")
        if permitido and arquivo.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            try:
                with Image.open(arquivo) as original:
                    if original.width * original.height <= 16_000_000:
                        imagem = ImageOps.exif_transpose(original).convert("RGBA")
                        imagem.thumbnail((900, 600))
                        buffer = BytesIO()
                        imagem.save(buffer, format="PNG")
                        return empresa["nome"], buffer.getvalue()
            except (ValueError, OSError, Image.DecompressionBombError):
                pass
    return empresa["nome"], None
