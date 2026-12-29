"""Every sentence the screen can show, read from the sources: the English file must have them all."""
import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
TOKEN = re.compile(
    r"""//[^\n]*|/\[(?:[^\]\\]|\\.)*\]\+?[^\n/]*/g|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`|"((?:[^"\\\n]|\\.)*)\""""
)
NOT_TEXT = re.compile(
    r"^M-?\d|^[A-Z][a-z]+Error$|^(Arrow|Page)\w+$|^(Enter|Home|End|Escape|F2|Content-Type|DELETE|POST|PUT|PATCH|Moi|Autres|SPEAKER_)$"
)


def on_screen() -> set[str]:
    found = set(re.findall(r'data-(?:t|tip)="([^"]*)"', (APP / "static/index.html").read_text("utf-8")))
    for name in ("app.js", "recorder.js"):
        for token in TOKEN.finditer((APP / "static" / name).read_text("utf-8")):
            text = token.group(1)
            if text and re.match(r"[A-ZÀ-Ý«{]", text) and len(text) > 1 and not NOT_TEXT.match(text):
                found.add(text)
    return found


def from_server() -> set[str]:
    """French sentences written in the server: errors and warnings."""
    found = set()
    for path in APP.glob("*.py"):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.match(r"[A-ZÀ-Ý]", node.value) and re.search(r"[éèàêùç]| (le|la|les|un|une|de|du|pas|est) ", node.value):
                    found.add(node.value)
    return found
