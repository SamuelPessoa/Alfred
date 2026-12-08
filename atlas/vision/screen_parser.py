"""
Extração de conteúdo da tela.

Duas estratégias, combinadas:
1. Se o modelo é vision_capable (config.yaml), a screenshot é anexada
   diretamente à mensagem enviada ao modelo (ver llm_client.py) — o
   próprio modelo "vê" a tela.
2. Sempre também rodamos OCR local (pytesseract) como texto estruturado
   de apoio: mais barato, determinístico, e útil como contexto extra ou
   fallback caso o modelo não seja multimodal.
"""
from __future__ import annotations

import os


from atlas.tools.registry import registry
from atlas.vision.screen_capture import capture_screen


def ocr_text(image_path: str, lang: str = "por+eng") -> str:
    import pytesseract
    from PIL import Image
    with Image.open(image_path) as img:
        return pytesseract.image_to_string(img, lang=lang, timeout=20)


def register_vision_tool(vision_cfg: dict):
    save_dir = vision_cfg["screenshot_dir"]
    max_width = vision_cfg.get("downscale_max_width", 1600)
    lang = vision_cfg.get("ocr_lang", "por+eng")

    @registry.register(
        {
            "type": "function",
            "function": {
                "name": "see_screen",
                "description": (
                    "Tira um screenshot da tela atual. Retorna o texto extraído "
                    "por OCR e o caminho da imagem (que é enviada ao modelo "
                    "automaticamente na próxima resposta, se o modelo aceitar imagem)."
                ),
                "parameters": {"type": "object", "properties": {}},
            },
        }
    )
    def _see_screen() -> dict:
        path = capture_screen(save_dir, max_width=max_width)
        text = ""
        try:
            text = ocr_text(path, lang=lang)
        except Exception as exc:  # tesseract pode não estar instalado no host
            text = f"[OCR indisponível: {exc}]"
        return {
            "image_path": path,
            "image_name": os.path.basename(path),
            "ocr_text": text.strip()[:4000],
        }
