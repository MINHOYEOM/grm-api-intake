"""238 SQL 시험이 만든 알림 메일 입력(member_alert_inputs 한 줄)을 발송 작업의 규칙에 넣어 본다. 값은 지어낸 것이다."""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import member_alert_service as svc  # noqa: E402

m = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
today = datetime.now(svc.KST).date().isoformat()
todos = svc.member_todos(m, today)
if "--no-ema" in sys.argv:                     # 239: 목록에는 있고 메일에는 나가지 않는다
    assert any(s["id"].startswith("ema-nitrosamine:") for s in m["signals"]), "입력에 EMA 줄이 없다"
    assert not [t for t in todos if t.signal.startswith("ema-nitrosamine:")], todos
    print("EMA 줄은 알림 메일에 없다")
    sys.exit(0)
if "--no-ema-signal" in sys.argv:              # 242: 239 와 같다
    assert any(s["id"].startswith("ema-signal:") for s in m["signals"]), "입력에 EMA 신호 줄이 없다"
    assert not [t for t in todos if t.signal.startswith("ema-signal:")], todos
    print("EMA 신호 줄은 알림 메일에 없다")
    sys.exit(0)
if "--no-mhra" in sys.argv:                    # 243: 239 와 같다
    assert any(s["id"].startswith("mhra:") for s in m["signals"]), "입력에 MHRA 줄이 없다"
    assert not [t for t in todos if t.signal.startswith("mhra:")], todos
    print("MHRA 줄은 알림 메일에 없다")
    sys.exit(0)
if "--no-gmp-notice" in sys.argv:              # 244: 목록에는 있고 메일에는 나가지 않는다
    assert any(s["id"].startswith("gmp:") for s in m["signals"]), "입력에 GMP 고시 줄이 없다"
    assert not [t for t in todos if t.signal.startswith("gmp:")], todos
    print("GMP 고시 줄은 알림 메일에 없다")
    sys.exit(0)
if "--no-kp" in sys.argv:                      # 241: 지난 고시라 목록에는 있고 메일에는 나가지 않는다
    assert [s for s in m["signals"] if s["id"] == "kp:2026-44"], "입력에 약전 줄이 없다"
    assert not [t for t in todos if t.signal.startswith("kp:")], todos
    print("약전 각조 줄은 알림 메일에 없다")
    sys.exit(0)
if "--own-unplaced" in sys.argv:               # 248: 제품에 잇지 못한 회사 자신의 처분·회수는 새 소식으로 나간다. 제목은 원문 그대로
    new = {t.signal for t in todos if t.kind == "new"}
    assert {"mfds-raw:u-api", "mfds-raw:u-attach", "mfds-raw:u-recall"} <= new, todos
    line = next(x for x in svc.mail_items(todos, m["signals"]) if "예시나트륨" in x["title"])
    assert "해당 원료의약품 제조업무정지" in line["title"] and not line.get("products"), line
    print("제품에 잇지 못한 처분·회수가 메일에 나간다")
    sys.exit(0)
got = sorted({(t.kind, t.signal.split(":")[0]) for t in todos if t.signal.startswith(("mfds-consign", "mfds-cert", "mfds-reexam"))})
assert got == [("due30", "mfds-cert"), ("due90", "mfds-reexam"), ("new", "mfds-consign")], got
certs = [t for t in todos if t.signal.startswith("mfds-cert")]
assert len({t.keys for t in certs}) == len(certs) == 3, certs            # 판정서마다 한 번
items = {x["title"]: x for x in svc.mail_items(todos, m["signals"])}
assert items["위탁 제조소 예시제조(주) 정제 제조업무정지"]["products"] == 2
print("알림 메일 규칙 확인 끝", got)
