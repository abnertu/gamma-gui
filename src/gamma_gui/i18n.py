"""The text of the app in its two languages. The English text is the key of each entry."""

LANGUAGES = {"zh_TW": "繁體中文", "en": "English"}
# The desktop language does not decide this, because the user reads Traditional Chinese on an English desktop.
DEFAULT_LANGUAGE = "zh_TW"

_TRADITIONAL_CHINESE = {
    "Settings": "設定",
    "Presets": "預設組合",
    "Main menu": "主選單",
    "Language": "語言",
    "No settings loaded": "尚未載入設定",
    "The settings editor is not built yet.": "設定編輯器尚未完成。",
    "No presets yet": "還沒有預設組合",
    "Presets are not built yet.": "預設組合功能尚未完成。",
}


class Translator:
    """Translate the text of the app into one language."""

    def __init__(self, language: str) -> None:
        self._entries = _TRADITIONAL_CHINESE if language == "zh_TW" else {}

    def __call__(self, text: str) -> str:
        """Return the translation, or the English text if the entry is missing."""
        return self._entries.get(text, text)
