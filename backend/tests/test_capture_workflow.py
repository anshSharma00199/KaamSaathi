from datetime import date as DateType, timedelta
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

# Ensure backend/ is on sys.path and use an isolated test SQLite database
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_DB_PATH = BACKEND_DIR / "test_kaamsaathi.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"

from app import main  # noqa: E402
from app.services.extractor import extract_event_and_tasks  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    main.Base.metadata.drop_all(bind=main.engine)
    main.ensure_schema()
    main.drafts.clear()
    main.confirmed_drafts.clear()
    yield
    main.Base.metadata.drop_all(bind=main.engine)


client = TestClient(main.app)


def _next_weekday(ref: DateType, target_wd: int) -> DateType:
    days_ahead = (target_wd - ref.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return ref + timedelta(days=days_ahead)


def _capture_extract_confirm(transcript: str):
    draft_res = client.post("/api/drafts", json={"transcript": transcript})
    assert draft_res.status_code == 200
    draft_id = draft_res.json()["draft_id"]

    extract_res = client.post(f"/api/drafts/{draft_id}/extract")
    assert extract_res.status_code == 200
    extracted = extract_res.json()["extracted"]

    confirm_res = client.post(
        f"/api/drafts/{draft_id}/confirm",
        json={"extracted": extracted, "transcript": transcript},
    )
    assert confirm_res.status_code == 200
    return draft_id, extracted, confirm_res.json()


def test_case_1_rani_sunday_followup_persists_task():
    transcript = (
        "Aaj main Rani ke ghar gayi thi. Uske bachche ka vaccination pending hai. "
        "Sunday ko dobara visit karke vaccination ka status check karna hai."
    )
    _, extracted, confirmed = _capture_extract_confirm(transcript)

    expected_sunday = _next_weekday(DateType.today(), 6).isoformat()
    assert len(extracted["tasks"]) == 1
    assert extracted["tasks"][0]["beneficiary"] == "Rani"
    assert extracted["tasks"][0]["due_date"] == expected_sunday
    assert len(confirmed["tasks"]) == 1

    tasks_res = client.get("/api/tasks")
    assert tasks_res.status_code == 200
    tasks = tasks_res.json()
    assert len(tasks) == 1
    assert tasks[0]["event_id"] == confirmed["event_id"]
    assert tasks[0]["beneficiary"] == "Rani"
    assert tasks[0]["due_date"] == expected_sunday
    assert tasks[0]["completed"] is False
    assert tasks[0]["status"] == "pending"

    dash = client.get("/api/dashboard").json()
    assert dash["events_total"] == 1
    assert dash["tasks_pending"] == 1
    assert dash["tasks_completed"] == 0

    report = client.get("/api/reports/daily").json()
    assert report["pending_tasks"] == 1
    assert report["completed_tasks"] == 0


def test_case_2_mohan_and_geeta_multiple_beneficiary_tasks():
    transcript = (
        "Mohan ke bachche ka vaccination pending hai, Geeta ka ANC check-up pending hai. "
        "Mohan ko kal call karna hai aur Geeta ka follow-up Friday ko karna hai."
    )
    _, _, confirmed = _capture_extract_confirm(transcript)

    assert len(confirmed["tasks"]) == 2
    tasks = client.get("/api/tasks").json()
    assert len(tasks) == 2

    by_ben = {t["beneficiary"]: t for t in tasks}
    assert "Mohan" in by_ben
    assert "Geeta" in by_ben
    assert by_ben["Mohan"]["due_date"] == (DateType.today() + timedelta(days=1)).isoformat()
    assert by_ben["Geeta"]["due_date"] == _next_weekday(DateType.today(), 4).isoformat()
    assert all(t["event_id"] == confirmed["event_id"] for t in tasks)


def test_case_3_completed_vaccination_no_unnecessary_task():
    transcript = (
        "Aaj Sita ke bachche ka vaccination complete ho gaya hai. "
        "Vaccination card check kiya. Abhi koi pending task nahi hai."
    )
    _, extracted, confirmed = _capture_extract_confirm(transcript)

    assert extracted["tasks"] == []
    assert confirmed["tasks"] == []
    assert client.get("/api/tasks").json() == []
    assert client.get("/api/dashboard").json()["tasks_pending"] == 0


def test_case_4_urgent_escalation_event():
    transcript = (
        "Pregnant woman ko severe pain ho raha hai. "
        "Family ko turant hospital jaane ko kaha aur ASHA worker ko inform kiya."
    )
    _, extracted, confirmed = _capture_extract_confirm(transcript)

    assert extracted["priority"] == "urgent"
    assert confirmed["priority"] == "urgent"
    assert confirmed["escalation_info"]
    assert "hospital" in confirmed["escalation_info"].lower()
    assert "do not rely on ai advice" in confirmed["escalation_info"].lower()
    assert confirmed["tasks"] == []


def test_no_invented_due_date_when_absent():
    res = extract_event_and_tasks("Ramesh ko follow-up call karna hai.", reference_date=DateType(2026, 11, 30))
    assert len(res["tasks"]) == 1
    assert res["tasks"][0]["beneficiary"] == "Ramesh"
    assert res["tasks"][0]["due_date"] is None


def test_duplicate_confirm_does_not_create_duplicate_tasks():
    transcript = "Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai."
    draft_id, extracted, first_confirm = _capture_extract_confirm(transcript)

    # Re-submitting the same draft_id should be idempotent
    second_confirm = client.post(
        f"/api/drafts/{draft_id}/confirm",
        json={"extracted": extracted, "transcript": transcript},
    )
    assert second_confirm.status_code == 200
    assert second_confirm.json()["event_id"] == first_confirm["event_id"]
    assert len(client.get("/api/events").json()) == 1
    assert len(client.get("/api/tasks").json()) == 1


def test_task_completion_updates_dashboard_and_reports():
    transcript = "Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai."
    _capture_extract_confirm(transcript)
    task = client.get("/api/tasks").json()[0]

    patch_res = client.patch(f"/api/tasks/{task['id']}", json={"completed": True})
    assert patch_res.status_code == 200
    assert patch_res.json()["completed"] is True
    assert patch_res.json()["status"] == "completed"

    dash = client.get("/api/dashboard").json()
    assert dash["tasks_pending"] == 0
    assert dash["tasks_completed"] == 1

    report = client.get("/api/reports/daily").json()
    assert report["pending_tasks"] == 0
    assert report["completed_tasks"] == 1


def test_priority_intelligence_low_medium_high():
    low_res = extract_event_and_tasks(
        "Community awareness meeting conducted, register update karna hai next week.",
        reference_date=DateType(2026, 11, 30),
    )
    assert len(low_res["tasks"]) == 1
    assert low_res["tasks"][0]["priority"] == "low"

    med_res = extract_event_and_tasks(
        "Meena ko iron medicine nahi mili, kal follow-up karna hai.",
        reference_date=DateType(2026, 11, 30),
    )
    assert len(med_res["tasks"]) == 1
    assert med_res["tasks"][0]["beneficiary"] == "Meena"
    assert med_res["tasks"][0]["priority"] == "medium"

    high_res = extract_event_and_tasks(
        "Pregnant woman ko severe pain aur high fever hai, kal status check karna hai.",
        reference_date=DateType(2026, 11, 30),
    )
    assert len(high_res["tasks"]) == 1
    assert high_res["tasks"][0]["beneficiary"] == "Pregnant woman"
    assert high_res["tasks"][0]["priority"] == "high"


def test_clarification_when_due_date_missing():
    res = extract_event_and_tasks(
        "Geeta ka check-up karwana hai.",
        reference_date=DateType(2026, 11, 30),
    )
    assert len(res["tasks"]) == 1
    assert res["tasks"][0]["beneficiary"] == "Geeta"
    assert res["tasks"][0]["due_date"] is None
    assert res["clarification_needed"] is True
    assert "Geeta" in res["clarification_question"]


def test_offline_sync_client_request_id_prevents_duplicates():
    transcript = "Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai."
    d1 = client.post("/api/drafts", json={"transcript": transcript}).json()["draft_id"]
    ext = client.post(f"/api/drafts/{d1}/extract").json()["extracted"]

    req_id = "offline-req-123"
    r1 = client.post(
        f"/api/drafts/{d1}/confirm",
        json={"extracted": ext, "transcript": transcript, "client_request_id": req_id},
    )
    assert r1.status_code == 200

    # Simulate retry with a new draft_id but same client_request_id
    d2 = client.post("/api/drafts", json={"transcript": transcript}).json()["draft_id"]
    r2 = client.post(
        f"/api/drafts/{d2}/confirm",
        json={"extracted": ext, "transcript": transcript, "client_request_id": req_id},
    )
    assert r2.status_code == 200
    assert r2.json()["event_id"] == r1.json()["event_id"]
    assert len(client.get("/api/events").json()) == 1
    assert len(client.get("/api/tasks").json()) == 1


def test_reminder_scheduling_evaluation_and_actions():
    transcript = "Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai."
    _capture_extract_confirm(transcript)

    rems = client.get("/api/reminders").json()
    assert rems["timezone"] == "Asia/Kolkata"
    assert len(rems["reminders"]) == 1
    rem_id = rems["reminders"][0]["id"]
    assert rems["reminders"][0]["status"] == "scheduled"

    # Simulate reminder time having arrived
    db = main.SessionLocal()
    try:
        r_obj = db.query(main.Reminder).filter(main.Reminder.id == rem_id).first()
        r_obj.remind_at = r_obj.remind_at - timedelta(days=14)
        db.commit()
    finally:
        db.close()

    eval_res = client.post("/api/reminders/evaluate").json()
    assert eval_res["due_count"] == 1
    assert eval_res["due"][0]["status"] == "due"

    # Snooze reminder
    snooze_res = client.post(
        f"/api/reminders/{rem_id}/action",
        json={"action": "snooze", "snooze_minutes": 30},
    ).json()
    assert snooze_res["status"] == "snoozed"

    # Complete from reminder
    comp_res = client.post(
        f"/api/reminders/{rem_id}/action",
        json={"action": "complete"},
    ).json()
    assert comp_res["status"] == "completed"
    assert client.get("/api/tasks").json()[0]["completed"] is True


def test_missed_task_intelligence_and_reschedule_preserves_history():
    transcript = "Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai."
    _capture_extract_confirm(transcript)
    task = client.get("/api/tasks").json()[0]
    original_due = task["due_date"]

    # Worker reports nobody was home
    missed_res = client.post(
        "/api/assistant/command",
        json={"utterance": "No, ghar par koi nahi mila"},
    ).json()
    assert missed_res["intent"] == "missed_recorded"
    assert missed_res["reason"] == "Beneficiary unavailable"
    assert missed_res["context"]["pending_action"] == "reschedule_missed"

    # Worker agrees to reschedule tomorrow
    resched_res = client.post(
        "/api/assistant/command",
        json={"utterance": "Haan", "context": missed_res["context"]},
    ).json()
    assert resched_res["intent"] == "rescheduled"

    updated_task = client.get("/api/tasks").json()[0]
    assert updated_task["original_due_date"] == original_due
    assert updated_task["rescheduled_count"] == 1
    assert updated_task["missed_reason"] == "Beneficiary unavailable"

    history = client.get(f"/api/tasks/{task['id']}/history").json()
    actions = [h["action"] for h in history]
    assert "created" in actions
    assert "missed" in actions
    assert "rescheduled" in actions


def test_voice_commands_briefing_completion_and_conversational_reports():
    _capture_extract_confirm("Aaj main Rani ke ghar gayi thi. Sunday ko dobara visit karna hai.")

    briefing = client.get("/api/briefing").json()
    assert briefing["total_pending"] == 1
    assert "1 pending" in briefing["spoken_summary"]

    rep1 = client.post(
        "/api/assistant/command",
        json={"utterance": "Aaj kitne ghar visit kiye?"},
    ).json()
    assert rep1["intent"] == "report"
    assert rep1["data"]["events_today"] == 1

    rep2 = client.post(
        "/api/assistant/command",
        json={"utterance": "Kitne follow-up pending hain?"},
    ).json()
    assert rep2["data"]["pending_tasks"] == 1

    comp = client.post(
        "/api/assistant/command",
        json={"utterance": "Rani ka task complete kar do"},
    ).json()
    assert comp["intent"] == "task_completed"
    assert client.get("/api/tasks").json()[0]["completed"] is True

    caps = client.get("/api/notifications/capabilities").json()
    assert caps["in_app_polling"] is True


def test_twelve_scenarios_priority_and_task_generation():
    ref = DateType(2026, 11, 30)

    # 1. Routine documentation -> Low priority
    s1 = extract_event_and_tasks("Register aur monthly documentation update karna hai.", reference_date=ref)
    assert len(s1["tasks"]) == 1
    assert s1["tasks"][0]["priority"] == "low"
    assert s1["tasks"][0]["priority_reason"]

    # 2. Ration scheme information -> Low/Medium
    s2 = extract_event_and_tasks("Ramesh ko ration scheme ki jankari deni hai.", reference_date=ref)
    assert len(s2["tasks"]) == 1
    assert s2["tasks"][0]["beneficiary"] == "Ramesh"
    assert s2["tasks"][0]["priority"] in ("low", "medium")

    # 3. Vaccination follow-up -> Medium
    s3 = extract_event_and_tasks("Rani ke bachche ka vaccination status check karna hai.", reference_date=ref)
    assert s3["tasks"][0]["priority"] == "medium"

    # 4. Routine ANC follow-up -> Medium
    s4 = extract_event_and_tasks("Geeta ka routine ANC follow-up Friday ko karna hai.", reference_date=ref)
    assert s4["tasks"][0]["priority"] == "medium"
    assert s4["tasks"][0]["due_date"] == "2026-12-04"

    # 5. Severe abdominal pain during pregnancy -> High
    s5 = extract_event_and_tasks("Pregnant woman ko severe abdominal pain ho raha hai.", reference_date=ref)
    assert len(s5["tasks"]) == 1
    assert s5["tasks"][0]["priority"] == "high"
    assert s5["tasks"][0]["beneficiary"] == "Pregnant woman"

    # 6. Child having difficulty breathing -> High
    s6 = extract_event_and_tasks("Child ko saans lene mein dikkat ho rahi hai.", reference_date=ref)
    assert len(s6["tasks"]) == 1
    assert s6["tasks"][0]["priority"] == "high"
    assert s6["tasks"][0]["beneficiary"] == "Child"

    # 7. Emergency referral -> High
    s7 = extract_event_and_tasks("Emergency referral to hospital needed for Sunita.", reference_date=ref)
    assert len(s7["tasks"]) == 1
    assert s7["tasks"][0]["priority"] == "high"

    # 8. Completed vaccination -> No unnecessary task
    s8 = extract_event_and_tasks("Sita ke bachche ka vaccination complete ho gaya hai. Koi pending task nahi hai.", reference_date=ref)
    assert s8["tasks"] == []

    # 9. Multiple beneficiaries -> Separate tasks
    s9 = extract_event_and_tasks(
        "Mohan ke bachche ka vaccination pending hai, Geeta ka ANC check-up pending hai. Mohan ko kal call karna hai aur Geeta ka follow-up Friday ko karna hai.",
        reference_date=ref,
    )
    assert len(s9["tasks"]) == 2
    assert {t["beneficiary"] for t in s9["tasks"]} == {"Mohan", "Geeta"}

    # 10 & 11. Explicit due dates vs missing due dates
    assert s9["tasks"][0]["due_date"] in ("2026-12-01", "2026-12-04")
    assert s1["tasks"][0]["due_date"] is None

    # 12. Persisted priority_reason in DB
    _, _, confirmed = _capture_extract_confirm("Rani ke bachche ka vaccination pending hai. Sunday ko dobara visit karna hai.")
    assert len(confirmed["tasks"]) == 1
    saved_task = client.get("/api/tasks").json()[0]
    assert saved_task["priority"] == "medium"
    assert saved_task["priority_reason"]


def test_devanagari_hindi_ration_scheme_autofills_and_persists():
    transcript = (
        "आज पूजा के घर विजिट किया। उसके घर पर राशन की प्रॉब्लम है और "
        "उन्हें गवर्नमेंट राशन स्कीम की जानकारी चाहिए। इस चीज को फॉलो अप करना है।"
    )
    _, extracted, confirmed = _capture_extract_confirm(transcript)

    assert len(extracted["tasks"]) == 1
    task_ext = extracted["tasks"][0]
    assert task_ext["beneficiary"] == "पूजा"
    assert "ration scheme" in task_ext["title"].lower()
    assert task_ext["due_date"] is None
    assert task_ext["priority"] in ("low", "medium")
    assert task_ext["priority_reason"]

    assert len(confirmed["tasks"]) == 1
    saved = client.get("/api/tasks").json()[0]
    assert saved["beneficiary"] == "पूजा"
    assert saved["due_date"] is None
    assert saved["priority"] in ("low", "medium")
    assert saved["priority_reason"]
