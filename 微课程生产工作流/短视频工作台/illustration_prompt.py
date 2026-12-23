"""Build a single Wan image prompt from a grounded metaphor and the shot's colors."""

from visual_outline import candidates

COMPOSITION = "16:9 扁平矢量插画，主体位于画面中下部，顶部留标题区，底部留字幕区，无文字、无水印、无界面截图。"
COLORS = {"paper": "底色", "ink": "深色", "panel": "衬色", "accent": "主色", "detail": "强调色"}


def build(row, palette):
    if row.get("screen_type") != "illustration":
        return ""
    metaphor = row.get("metaphor")
    quote = metaphor.get("quote", "") if isinstance(metaphor, dict) else metaphor
    if not isinstance(quote, str) or not quote.strip():
        return ""
    keywords = [word.strip() for word in row.get("keywords", ()) if isinstance(word, str) and word.strip()]
    if len(keywords) < 2:
        keywords.extend(candidates(row.get("spoken", "")))
        keywords.extend(word for word in (row["title"].strip(), quote.strip()) if word)
    keywords = list(dict.fromkeys(keywords))[:3]
    return "\n".join((
        "风格包色板 " + "、".join(f"{name} {palette[key]}" for key, name in COLORS.items() if key in palette),
        "本镜主题 " + row["title"],
        "比喻原文 " + quote.strip(),
        "画面关键词 " + "、".join(keywords),
        COMPOSITION,
    ))
