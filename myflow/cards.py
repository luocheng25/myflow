"""python3 ~/myflow/myflow/cards.py: checks the experience cards and writes knowledge/INDEX.md from their heads. The index is never edited by hand."""
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent / "knowledge"
KINDS = {"technique": "做法", "pitfall": "坑", "dead-end": "死路", "measurement": "测量规律"}


def head(path):
    lines = path.read_text().split("---\n", 2)[1].splitlines()
    return dict(map(str.strip, x.split(":", 1)) for x in lines if ":" in x)


def problems(cards):
    for p, d in cards.items():
        if lost := [k for k in ("name", "kind", "summary", "applies", "confidence", "evidence") if not d.get(k)]:
            yield f"{p.name} 缺 {'、'.join(lost)}"
        elif d["name"] != p.stem or d["kind"] not in KINDS:
            yield f"{p.name}：name 要和文件名一样，kind 是 {'、'.join(KINDS)} 之一"


def index(cards):
    rows = sorted((d["kind"], d["name"], d["summary"], d["applies"], d["confidence"]) for d in cards.values())
    return "\n".join(["# 经验卡索引（生成的，不要手改）", "", "按关键词找，挑相关的打开；卡片是先验，以本机测量为准。", "", "| kind | card | summary | applies | conf |", "|---|---|---|---|---|",
                      *(f"| {kind} | [{name}](cards/{name}.md) | {summary.replace('|', '/')} | {applies.replace('|', '/')} | {conf} |" for kind, name, summary, applies, conf in rows), ""])


if __name__ == "__main__":
    cards = {p: head(p) for p in sorted((HOME / "cards").glob("*.md"))}
    if wrong := list(problems(cards)):
        sys.exit("\n".join(wrong))
    (HOME / "INDEX.md").write_text(index(cards)); print(f"{len(cards)} 张卡，索引写好了")
