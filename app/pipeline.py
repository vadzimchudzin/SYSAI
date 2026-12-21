"""Meeting pipeline: audio -> transcript -> report -> approval -> delivery, plus Telegram update handling."""
import datetime as dt
import logging
import pathlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func

from . import (analyze, assistant, audio_archive, bitrix, checkpoints, config, deadlines, delivery, diarize, llm, render,
               report_archive, settings_store, telegram, transcribe, userbot, voice, waveform)
from .db import (ConversationMessage, DeadlineRequest, Delivery, Employee, Meeting, SessionLocal, Task, TelegramChat,
                 now)

log = logging.getLogger("sysai.pipeline")
POOL = ThreadPoolExecutor(max_workers=config.WORKERS, thread_name_prefix="sysai-job")
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".opus", ".webm", ".flac", ".aac", ".mp4", ".wma", ".amr"}


# ----------------------------------------------------------------------------- helpers
class Cancelled(Exception):
    """The meeting was stopped by hand while this thread was processing it."""


_RUN = threading.local()   # which meeting run this worker thread is doing: (meeting id, generation)
_GEN: dict = {}            # meeting id -> generation; a stop bumps it so the old run aborts at its next step


def _alive(meeting_id: int):
    if getattr(_RUN, "mid", None) == meeting_id and getattr(_RUN, "gen", None) != _GEN.get(meeting_id, 0):
        raise Cancelled(meeting_id)


def _set(meeting_id: int, **kw):
    _alive(meeting_id)
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        for k, v in kw.items():
            setattr(m, k, v)
        s.commit()


def load(s, meeting_id: int) -> Meeting:
    m = s.get(Meeting, meeting_id)
    _ = [(t.assignee, t.target_employee) for t in m.tasks]  # eager-load for rendering outside the session
    _ = list(m.deliveries)
    _ = list(m.checkpoints)
    _ = list(m.dialogue)
    _ = list(m.escalations)
    _ = list(m.report_versions)
    return m


def tg_safe(fn, *a, **kw):
    """Telegram errors must not crash the pipeline; they are logged and returned."""
    if not config.telegram_enabled():
        log.info("telegram off: %s %s", fn.__name__, a[:1])
        return None
    try:
        return fn(*a, **kw)
    except Exception as e:  # noqa: BLE001
        log.warning("telegram %s failed: %s", fn.__name__, e)
        return None


def submit(meeting_id: int):
    if config.TESTING:
        process(meeting_id)
    else:
        POOL.submit(process, meeting_id)


# ----------------------------------------------------------------------------- processing
def create_meeting(filename: str, audio_path: str = "", source: str = "web", title: str = "",
                   meeting_date: dt.date | None = None, options: dict | None = None) -> int:
    with SessionLocal() as s:
        m = Meeting(filename=filename, audio_path=audio_path, source=source, title=title, options=options or {},
                    meeting_date=meeting_date or deadlines.today(), status="queued", progress="В очереди")
        s.add(m)
        s.commit()
        return m.id


OPEN_TASK_STATUSES = ("draft", "sent", "awaiting_deadline", "in_progress", "blocked", "assistant_todo", "assistant_waiting")


def open_tasks_brief(meeting_id: int, limit: int = 40) -> str:
    """Open tasks of earlier meetings, one line each, so the analyst sees what is already in progress."""
    with SessionLocal() as s:
        rows = (s.query(Task).filter(Task.meeting_id != meeting_id, Task.status.in_(OPEN_TASK_STATUSES))
                .order_by(Task.id.desc()).limit(limit).all())
        lines = []
        for task in rows:
            if task.executor == "assistant":
                who = "ассистент"
            else:
                who = task.assignee.name if task.assignee else (task.assignee_name or "не назначен")
            lines.append(f"- {task.title[:160]} — {who}")
        return "\n".join(lines)


def meeting_settings(meeting_id: int) -> dict:
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        settings = settings_store.for_meeting(m.options)
        if (m.report or {}).get("requires_review"):
            settings["approval_required"] = True
        return settings


_PROCESSING_LOCK = threading.Lock()
_PROCESSING = set()


def process(meeting_id: int):
    # One application process is required (also for startup outbox recovery).
    # Repeated submissions within that process must not run the same stages twice.
    with _PROCESSING_LOCK:
        if meeting_id in _PROCESSING:
            return
        _PROCESSING.add(meeting_id)
        gen = _GEN.get(meeting_id, 0)
    _RUN.mid, _RUN.gen = meeting_id, gen
    try:
        _process(meeting_id)
    except Cancelled:
        log.info("meeting %s: processing stopped by hand", meeting_id)
    finally:
        _RUN.mid = None
        with _PROCESSING_LOCK:
            if _GEN.get(meeting_id, 0) == gen:  # a newer run started after a stop owns the slot now
                _PROCESSING.discard(meeting_id)


STOPPABLE = ("queued", "transcribing", "analyzing")


def cancel_processing(meeting_id: int) -> bool:
    """«Остановить обработку»: a stuck or unwanted run ends at its next step; «Продолжить обработку» starts it again."""
    with SessionLocal() as s:
        changed = s.query(Meeting).filter(Meeting.id == meeting_id, Meeting.status.in_(STOPPABLE)).update(
            {Meeting.status: "error", Meeting.progress: "Остановлено",
             Meeting.error: "Обработка остановлена вручную. Нажмите «Продолжить обработку», чтобы запустить заново."},
            synchronize_session=False)
        s.commit()
    if changed:
        with _PROCESSING_LOCK:
            _GEN[meeting_id] = _GEN.get(meeting_id, 0) + 1
            _PROCESSING.discard(meeting_id)
    return bool(changed)


def _process(meeting_id: int):
    try:
        with SessionLocal() as s:
            m = s.get(Meeting, meeting_id)
            if not m or m.status not in ("queued", "transcribing", "analyzing"):
                return  # Late/duplicate submissions must not re-open delivered meetings.
            if s.query(Delivery).filter_by(meeting_id=meeting_id, phase="final").first():
                return  # Never rebuild tasks or re-plan an existing final outbox.
            audio_path, source, mdate = m.audio_path, m.source, m.meeting_date or deadlines.today()
            saved = m.transcript
            saved_report = m.report
            total = m.duration_sec
        settings = meeting_settings(meeting_id)
        terms = _directory_terms()
        if terms:  # names and nicknames from the directory help to hear and to spell people correctly
            glossary = (settings.get("glossary") or "").strip()
            settings = dict(settings, glossary=(glossary + ("; " if glossary else "") + "имена сотрудников: " + ", ".join(terms))[:2500])
        if saved_report is not None:
            # Crash after _save_report committed: tasks and their IDs are already durable.
            _set(meeting_id, status="analyzing", error="")
            _ensure_waveform(meeting_id, audio_path, source, saved or [], total)
            _keep_recording(meeting_id, audio_path, source)
            _finish_processing(meeting_id, audio_path, settings)
            return
        if source != "demo" and not config.llm_enabled():
            raise llm.LLMError("Для обработки настоящей записи нужен ключ OpenRouter. Демо запускается отдельно.")
        checkpoint = checkpoints.Store(meeting_id)
        allowed, people, attendees = _participants(meeting_id)
        if attendees:
            settings = dict(settings, attendees=attendees)
        if saved is not None:
            segments = saved
        else:
            _set(meeting_id, status="transcribing", progress="Расшифровка записи", error="")
            if source == "demo":
                total, segments = transcribe.mock_transcribe()
            else:
                if (not audio_path or not pathlib.Path(audio_path).is_file()) and source == "ticnote":
                    from . import ticnote_ingest  # the disk was wiped (restart): take the audio from TicNote again
                    _set(meeting_id, progress="Скачиваю запись с TicNote заново")
                    audio_path = ticnote_ingest.restore_audio(meeting_id)
                if not audio_path or not pathlib.Path(audio_path).is_file():
                    raise llm.LLMError("Исходное аудио не найдено; загрузите запись заново")
                # Kept next to the transcription, not after it: a restart of a free instance (a deploy, its sleep) then
                # finds the copy already in the storage much more often. Called again below once the transcript is saved.
                _keep_recording(meeting_id, audio_path, source)
                recognition, traces = {}, {}
                total, segments = transcribe.transcribe(audio_path, dict(settings, _participants=allowed),
                                                        progress=lambda p: _set(meeting_id, progress=p), checkpoint=checkpoint,
                                                        info=recognition, traces=traces)
                _note_recognition(meeting_id, recognition)
                segments, how = diarize.relabel(audio_path, segments, total, settings, people=people,
                                                progress=lambda p: _set(meeting_id, progress=p),
                                                meeting_id=meeting_id, allowed=allowed, word_times=traces.get("times"))
                _note_diarization(meeting_id, how)
                segments = _name_speakers(segments, allowed, meeting_id)
        # A transcript made by this run replaces any earlier one: corrections made to that one do not apply to it.
        fresh = {} if saved is not None else {"transcript_auto": None, "transcript_edits": None}
        _set(meeting_id, transcript=segments, duration_sec=total, status="analyzing",
             progress="Составление отчёта и задач", **fresh)
        outline_job = _start_waveform(meeting_id, audio_path, source, segments, total)
        _keep_recording(meeting_id, audio_path, source)
        if saved is None and source != "demo":  # voices the conversation proves surely, for the next meetings
            from . import voice_memory
            voice_memory.remember_safely(meeting_id, by="обработка", path=audio_path)
        with SessionLocal() as s:
            employees = s.query(Employee).filter(Employee.active.is_(True)).all()
            for employee in employees:
                for membership in employee.department_memberships:
                    _ = membership.department.name if membership.department else ""
        settings = dict(settings, open_tasks=open_tasks_brief(meeting_id))
        report = analyze.mock_report(employees, mdate) if source == "demo" else analyze.analyze(
            segments, employees, settings, mdate, progress=lambda p: _set(meeting_id, progress=p), checkpoint=checkpoint)
        _save_report(meeting_id, report, settings)
        if outline_job is not None:
            outline_job.join(WAVEFORM_WAIT)  # the original is deleted next (see WAVEFORM_WAIT)
        _finish_processing(meeting_id, audio_path, settings)
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("meeting %s failed", meeting_id)
        _set(meeting_id, status="error", progress="Ошибка", error=str(e)[:2000])


# Seconds to let the outline decode finish before the original is deleted. A decoder that has the file open keeps
# reading it after the unlink (POSIX), so this only covers a decoder that has not started yet; the report never waits long.
WAVEFORM_WAIT = 120


def _ensure_waveform(meeting_id, audio_path, source, segments, total):
    """Store the loudness outline for the voice diagram once, while the original is still on disk.

    The diagram is decoration: any failure here is logged and never stops the meeting."""
    try:
        with SessionLocal() as s:
            m = s.get(Meeting, meeting_id)
            if m is None or m.waveform:
                return
        if source == "demo":
            outline = waveform.synthetic(segments, total)  # the demo has a transcript but no recording
        elif audio_path and pathlib.Path(audio_path).is_file():
            outline = waveform.compute(audio_path, duration_hint=total)
        else:
            return
        if outline:
            with SessionLocal() as s:
                m = s.get(Meeting, meeting_id)
                if m is not None and not m.waveform:
                    m.waveform = outline
                    s.commit()
    except Exception:  # noqa: BLE001
        log.warning("waveform for meeting %s was not saved", meeting_id, exc_info=True)


def _start_waveform(meeting_id, audio_path, source, segments, total):
    """Decode the outline next to the report analysis (network-bound), so it adds no waiting; None when not needed."""
    if config.TESTING or source == "demo" or not audio_path or not pathlib.Path(audio_path).is_file():
        _ensure_waveform(meeting_id, audio_path, source, segments, total)
        return None
    job = threading.Thread(target=_ensure_waveform, args=(meeting_id, audio_path, source, segments, total),
                           name=f"waveform-{meeting_id}", daemon=True)
    job.start()
    return job


def _keep_recording(meeting_id, audio_path, source):
    """Hand the original to the recordings storage (audio_archive.py) before it is deleted. It links the file at once and
    compresses and uploads it in the background; like the outline, it never stops the meeting."""
    try:
        audio_archive.start(meeting_id, audio_path, source)
    except Exception:  # noqa: BLE001
        log.warning("recording of meeting %s was not handed to the storage", meeting_id, exc_info=True)


def _participants(meeting_id: int):
    """(employee ids whose names voices may get or None for anybody, number of participants, «Присутствовали» line).

    A meeting without a list takes the people of its regular meeting from «Напоминания» first (participants.py)."""
    from . import participants
    try:
        with SessionLocal() as s:
            m = s.get(Meeting, meeting_id)
            if participants.ensure(s, m):
                s.commit()
            if not participants.is_set(m):
                return None, 0, ""
            return participants.employee_ids(m), participants.count(m), ", ".join(participants.present(s, m))
    except Exception:  # noqa: BLE001  the list is a hint: without it the meeting is processed as before
        log.exception("participants of meeting %s are unavailable", meeting_id)
        return None, 0, ""


def _note_recognition(meeting_id: int, info: dict) -> None:
    """Keep what the checks of the recognition found (shown on the meeting page): the engine, missed speech heard
    again, doubtful words checked by ear, invented phrases dropped (transcribe.py, verify.py)."""
    try:
        with SessionLocal() as s:
            m = s.get(Meeting, meeting_id)
            if m is not None:
                m.options = dict(m.options or {}, recognition=dict(info, at=now().isoformat(timespec="seconds")))
                s.commit()
    except Exception:  # noqa: BLE001
        log.warning("recognition note of meeting %s was not saved", meeting_id, exc_info=True)


def _note_diarization(meeting_id: int, how: dict) -> None:
    """Keep how the voices were labelled (shown on the meeting page): the way, the number of voices, a failure."""
    try:
        with SessionLocal() as s:
            m = s.get(Meeting, meeting_id)
            if m is not None:
                m.options = dict(m.options or {}, diarization=dict(how, at=now().isoformat(timespec="seconds")))
                s.commit()
    except Exception:  # noqa: BLE001
        log.warning("diarization note of meeting %s was not saved", meeting_id, exc_info=True)


def _name_speakers(segments: list, allowed=None, meeting_id: int | None = None) -> list:
    """«Спикер 2» becomes «Ольга Кузнецова» when the conversation proves it surely enough (see speakers.py); the
    candidates of the voices left unnamed are kept for «Кто это?» on the meeting page (speaker_hints.py).

    allowed: the employee ids of the meeting's participants; names of other people are never given to its voices."""
    from . import speaker_hints, speakers
    try:
        with SessionLocal() as s:
            query = s.query(Employee).filter(Employee.active.is_(True))
            if allowed is not None:
                query = query.filter(Employee.id.in_(list(allowed) or [-1]))
            people = query.all()
            found = {}
            named, mapping = speakers.name_speakers(segments, people, found=found)
            m = s.get(Meeting, meeting_id) if meeting_id is not None else None
            if m is not None and (found.get("named") or found.get("ask") or (m.options or {}).get("speaker_hints")):
                speaker_hints.save(m, found)
                s.commit()
        return named
    except Exception:  # noqa: BLE001  naming must never lose a transcript
        log.exception("speaker naming failed")
        return segments


def _directory_terms(limit: int = 80) -> list:
    """Names, aliases, roles and duty phrases that help spelling without inventing speech."""
    with SessionLocal() as s:
        people = s.query(Employee).filter(Employee.active.is_(True)).order_by(Employee.id).all()
        found, seen = [], set()
        for person in people:
            candidates = [person.name, *person.alias_list(), person.position]
            for field in ("department", "competencies", "responsibilities"):
                value = str(getattr(person, field, "") or "")
                candidates.extend(re.split(r"[,;\n]+", value))
            for membership in person.department_memberships:
                department = membership.department
                if department is None or not department.active:
                    continue
                candidates.extend([department.name, membership.role])
                candidates.extend(re.split(r"[,;\n]+", membership.responsibilities or ""))
            for raw in candidates:
                term = str(raw or "").strip(" \t-•")
                key = term.casefold()
                if term and len(term) <= 100 and key not in seen:
                    found.append(term)
                    seen.add(key)
                    if len(found) >= limit:
                        return found
        return found



def review_plan(meeting, settings: dict) -> dict:
    """What leaves the building after approval, from the saved data alone (no model calls, so it is cheap to show)."""
    people, unassigned, assistant_tasks = {}, [], []
    for task in meeting.tasks:
        if task.executor == "assistant":
            assistant_tasks.append({"title": task.title, "status": task.status})
        elif task.assignee is None:
            unassigned.append({"title": task.title, "said": task.assignee_name or "не назначен"})
        else:
            person = people.setdefault(task.assignee_id, {
                "id": task.assignee_id, "name": task.assignee.name, "reachable": bool(task.assignee.telegram_chat_id), "tasks": []})
            person["tasks"].append({"title": task.title,
                                    "deadline": deadlines.fmt(task.deadline) if task.deadline else "без срока"})
    return {"reviewers": [str(x) for x in settings.get("approver_chat_ids") or []],
            "groups": [str(x) for x in settings.get("report_chat_ids") or []],
            "send_tasks": bool(settings.get("send_tasks_to_assignees")),
            "people": list(people.values()), "unassigned": unassigned, "assistant": assistant_tasks}


def _force_review_options(m):
    """Persist the safety override, including reports recovered after a crash."""
    if (m.report or {}).get("requires_review"):
        m.options = dict(m.options or {}, approval_required=True)
        return True
    return False


def _finish_processing(meeting_id, audio_path, settings):
    _alive(meeting_id)
    with SessionLocal() as s:
        if _force_review_options(s.get(Meeting, meeting_id)):
            settings = dict(settings, approval_required=True)
        s.commit()
    # Originals remain on DATA_DIR's persistent disk until the report is committed.
    # Missing/undeletable originals after that point do not invalidate a saved report.
    if audio_path:
        path = pathlib.Path(audio_path)
        removed = False
        try:
            path.unlink(missing_ok=True)
            removed = True
        except OSError:
            if path.exists():
                log.warning("Cannot remove processed audio for meeting %s", meeting_id)
            else:
                removed = True
        if removed:
            _set(meeting_id, audio_path="")
    if settings["approval_required"]:
        request_approval(meeting_id)
    else:
        submit_deliver(meeting_id, allowed=("analyzing",))


def retry_processing(meeting_id):
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        if not m or m.status != "error" or s.query(Delivery).filter_by(meeting_id=meeting_id, phase="final").first():
            return False
        changed = s.query(Meeting).filter_by(id=meeting_id, status="error").update(
            {Meeting.status: "queued", Meeting.error: "", Meeting.progress: "Возобновление обработки"},
            synchronize_session=False)
        s.commit()
    if changed:
        submit(meeting_id)
    return bool(changed)


def _review_open_task_matches(s, meeting_id, report):
    """Do not silently merge separate work or start a second copy of an open task."""
    tasks = report.get("tasks") or []
    if not tasks:
        return report
    key = lambda title: " ".join((title or "").casefold().replace("ё", "е").split())
    roster = {}
    rows = (s.query(Task).join(Meeting, Meeting.id == Task.meeting_id)
            .filter(Task.meeting_id != meeting_id, Task.status.in_(OPEN_TASK_STATUSES),
                    Task.assignee_id.is_not(None), Task.executor == "person").all())
    for previous in rows:
        if previous.status == "draft":
            # Do not suppress a new candidate on the authority of an unapproved draft.
            continue
        roster.setdefault((key(previous.title), previous.assignee_id), []).append(previous)
    kept, notes = [], []
    for task in tasks:
        matches = (roster.get((key(task["title"]), task.get("employee_id")), [])
                   if (task.get("executor") or "person") == "person" else [])
        if not matches:
            kept.append(task)
            continue
        ids = ", ".join(f"#{previous.id}" for previous in matches)
        notes.append(f"«{task['title']}» совпадает с открытой задачей {ids} по названию и исполнителю. "
                     "Проверьте, повтор это или новое поручение.")
        # Only suppress an unambiguous explicit repeat with no proposed deadline change.
        # Other exact title/owner matches stay visible as review candidates, not automatic merges.
        previous = matches[0]
        same_deadline = (not task.get("deadline") or
                         (previous.deadline and previous.deadline.isoformat() == task["deadline"]))
        same_evidence = bool(previous.source_quote and key(previous.source_quote) == key(task.get("quote")))
        if task.get("repeat_candidate") and len(matches) == 1 and same_deadline and same_evidence:
            notes.append(f"Новый дубль не создан. Цитата ({task.get('time') or 'без таймкода'}): «{task.get('quote') or ''}».")
        else:
            kept.append(task)
    return ({**report, "tasks": kept, "requires_review": True,
             "assignment_notes": [*(report.get("assignment_notes") or []), *notes]} if notes else report)


def _save_report(meeting_id: int, report: dict, settings: dict):
    _alive(meeting_id)
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        report = _review_open_task_matches(s, meeting_id, report)
        m.report = report
        _force_review_options(m)
        m.title = m.title or report.get("title", "")
        m.tasks.clear()
        for t in report.get("tasks", []):
            d = dt.date.fromisoformat(t["deadline"]) if t.get("deadline") else None
            src = "stated" if d else "none"
            if not d and not report.get("requires_review") and settings["deadline_mode"] == "default":
                d, src = deadlines.add_business_days(deadlines.today(), int(settings["default_deadline_days"])), "default"
            m.tasks.append(Task(title=t["title"], description=t.get("description", ""), assignee_id=t.get("employee_id"),
                                assignee_name=t.get("assignee_name", ""), target_employee_id=t.get("target_employee_id"),
                                target_employee_name=t.get("target_employee_name", ""),
                                executor=t.get("executor") or "person", action_type=t.get("action_type") or "",
                                counterparts=t.get("counterparts") or [], routing_note=(t.get("routing_note") or "")[:500],
                                deadline=d, deadline_source=src,
                                deadline_quote=t.get("deadline_quote", ""), priority=t.get("priority", "medium"),
                                source_quote=t.get("quote", ""), source_time=t.get("time", "")))
        s.commit()


def request_approval(meeting_id: int):
    settings = meeting_settings(meeting_id)
    with SessionLocal() as s:
        changed = s.query(Meeting).filter(Meeting.id == meeting_id,
                                         Meeting.status.in_(("analyzing", "awaiting_approval", "rejected"))).update(
            {Meeting.progress: Meeting.progress}, synchronize_session=False)
        if not changed:
            return
        m = load(s, meeting_id)
        approvers = settings.get("approver_chat_ids") or []
        revision = int((m.options or {}).get("approval_revision", 0)) + 1
        pdf = render.report_pdf(m, settings) if approvers else None
        ai = userbot.ai_mode()
        draft_text = ""
        if ai and approvers:  # one message for all reviewers, written by the model; raises VoiceError, nothing is sent then
            link = f"{config.PUBLIC_URL}/meetings/{meeting_id}" if config.PUBLIC_URL else ""
            draft_text = voice.for_reviewer(m, link)
        buttons = [[{"text": "✅ Отправить", "callback_data": f"ap:{meeting_id}:{revision}"},
                    {"text": "❌ Отклонить", "callback_data": f"rj:{meeting_id}:{revision}"}]]
        if config.PUBLIC_URL:
            buttons.append([{"text": "✏️ Править в панели", "url": f"{config.PUBLIC_URL}/meetings/{meeting_id}"}])
        m.options = dict(m.options or {}, approver_chat_ids=approvers, approval_revision=revision,
                         approval_formatting={key: settings.get(key) for key in ("company_name", "accent_color", "include_transcript_in_pdf")})
        m.status, m.progress = "awaiting_approval", "Ожидает проверки"
        if not approvers:
            m.progress = "Ожидает проверки в панели (проверяющие в Telegram не выбраны)"
        s.query(Delivery).filter(Delivery.meeting_id == meeting_id, Delivery.phase == "draft",
                                 Delivery.status.in_(("pending", "failed", "uncertain"))).update(
            {Delivery.status: "cancelled"}, synchronize_session=False)
        for chat in approvers:
            if ai:  # the AI employee talks first and attaches the file; no buttons, the reviewer answers in words
                delivery.enqueue(s, meeting_id, "draft", "summary", chat,
                                 {"text": draft_text, "approval_revision": revision}, revision=str(revision))
                delivery.enqueue(s, meeting_id, "draft", "pdf", chat,
                                 {"filename": render.pdf_name(m), "caption": "", "approval_revision": revision},
                                 document=pdf, revision=str(revision))
                continue
            delivery.enqueue(s, meeting_id, "draft", "pdf", chat,
                             {"filename": render.pdf_name(m), "caption": "Черновик отчёта", "approval_revision": revision},
                             document=pdf, revision=str(revision))
            delivery.enqueue(s, meeting_id, "draft", "summary", chat,
                             {"text": render.summary_message(m, settings, draft=True), "buttons": buttons,
                              "approval_revision": revision}, revision=str(revision))
        s.commit()
    delivery.flush(meeting_id, "draft")


def _hold_unapproved_review(meeting_id):
    """Do not resume final sends for a review draft without human approval."""
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        if not m or not (m.report or {}).get("requires_review") or m.approved_at:
            return False
        if m.status not in ("queued", "transcribing", "analyzing", "awaiting_approval", "rejected",
                            "delivery_queued", "sending", "delivery_failed", "delivery_retry"):
            return False
        _force_review_options(m)
        already_held = m.status in ("awaiting_approval", "rejected")
        if not already_held:
            m.status = "analyzing"
        s.commit()
    if not already_held:
        request_approval(meeting_id)
    return True


def deliver(meeting_id: int):
    if _hold_unapproved_review(meeting_id):
        return
    with SessionLocal() as s:
        claimed = s.query(Meeting).filter_by(id=meeting_id, status="delivery_queued").update(
            {Meeting.status: "sending", Meeting.progress: "Отправка"}, synchronize_session=False)
        s.commit()
    if not claimed:
        return
    settings = meeting_settings(meeting_id)
    with SessionLocal() as s:
        m = load(s, meeting_id)
        planned = (m.options or {}).get("delivery_planned") or s.query(Delivery).filter_by(meeting_id=meeting_id, phase="final").count()
    if not planned:
        _plan_delivery(m, settings)
    delivery.flush(meeting_id, "final")
    with SessionLocal() as s:
        rows = s.query(Delivery).filter_by(meeting_id=meeting_id, phase="final").all()
        pending = sum(r.status == "pending" for r in rows)
        failed = sum(r.status in ("failed", "uncertain", "sending") for r in rows)
        sent = sum(r.status == "sent" for r in rows)
        m = s.get(Meeting, meeting_id)
        m.status = "delivery_failed" if failed else ("delivery_retry" if pending else "done")
        m.progress = f"Доставлено {sent} из {len(rows)}; требуют внимания: {failed}; в очереди: {pending}"
        m.error = "Есть неподтверждённые отправки — смотрите журнал доставки" if failed else ""
        m.sent_at = now() if not failed and not pending else None
        if not rows:
            m.status, m.progress, m.sent_at = "ready", "Отчёт готов; получатели рассылки не выбраны", None
        s.commit()
    if userbot.ai_mode():
        assistant.schedule(meeting_id)
    from . import memory
    memory.schedule_learning(meeting_id)  # the approved meeting teaches the memory (facts with quotes)


_TALKING_HOURS = 8


def _already_talking(s, employee) -> bool:
    """Was there any message with this person in the last hours? Then a new message does not start with a greeting."""
    if employee is None or not employee.telegram_user_id:
        return False
    since = now() - dt.timedelta(hours=_TALKING_HOURS)
    return s.query(ConversationMessage).filter(ConversationMessage.chat_id == employee.telegram_user_id,
                                               ConversationMessage.created_at > since).count() > 0


def _plan_delivery_ai(m, settings):
    """After approval the AI employee writes to the group and to each employee, in its own words."""
    with SessionLocal() as s:
        meeting = load(s, m.id)
        archived = report_archive.ensure(s, meeting, settings)
        for chat in settings.get("report_chat_ids") or []:
            delivery.enqueue(s, m.id, "final", "summary", chat, lambda: {"text": voice.for_group(meeting)})
            delivery.enqueue(s, m.id, "final", "pdf", chat, {"filename": render.pdf_name(m), "caption": ""},
                             document=archived.pdf)
        orphan, by_chat = [], {}
        for t in meeting.tasks:
            if t.executor == "assistant":  # the AI employee does these itself, see assistant.py
                continue
            chat = t.assignee.telegram_chat_id if t.assignee else ""
            if settings["send_tasks_to_assignees"] and chat:
                by_chat.setdefault(chat, []).append(t)
            elif not chat:
                t.status = "no_recipient"
                orphan.append(t)
            if settings.get("bitrix_enabled") and t.assignee and t.assignee.bitrix_user_id and not t.bitrix_task_id:
                try:
                    t.bitrix_task_id = bitrix.create_task(t, meeting)
                except Exception as e:  # noqa: BLE001
                    log.warning("bitrix task failed: %s", e)
        for chat, tasks in by_chat.items():
            talking = _already_talking(s, tasks[0].assignee)
            delivery.enqueue(s, m.id, "final", "tasks", chat,
                             lambda: {"text": voice.for_assignee(meeting, tasks[0].assignee, tasks, talking)},
                             task_ids=[t.id for t in tasks])
        if orphan:
            for chat in settings.get("approver_chat_ids") or []:
                delivery.enqueue(s, m.id, "final", "orphan", chat, lambda: {"text": voice.for_unassigned(meeting, orphan)},
                                 task_ids=[t.id for t in orphan])
        meeting.options = dict(meeting.options or {}, delivery_planned=True)
        s.commit()


def _plan_delivery(m, settings):
    if userbot.ai_mode():
        return _plan_delivery_ai(m, settings)
    with SessionLocal() as s:
        meeting = load(s, m.id)
        archived = report_archive.ensure(s, meeting, settings)
        pdf = archived.pdf
        for chat in settings.get("report_chat_ids") or []:
            delivery.enqueue(s, m.id, "final", "summary", chat, {"text": render.summary_message(m, settings)})
            delivery.enqueue(s, m.id, "final", "pdf", chat,
                             {"filename": render.pdf_name(m), "caption": f"📎 Полный отчёт: {render.e(m.title)}"}, document=pdf)
        orphan, by_chat = [], {}
        for t in meeting.tasks:
            chat = t.assignee.telegram_chat_id if t.assignee else ""
            if settings["send_tasks_to_assignees"] and chat:
                by_chat.setdefault(chat, []).append(t)
            elif not chat:
                t.status = "no_recipient"
                orphan.append(t)
            if settings.get("bitrix_enabled") and t.assignee and t.assignee.bitrix_user_id and not t.bitrix_task_id:
                try:
                    t.bitrix_task_id = bitrix.create_task(t, meeting)
                except Exception as e:  # noqa: BLE001
                    log.warning("bitrix task failed: %s", e)
        for chat, tasks in by_chat.items():
            digest = delivery.enqueue(s, m.id, "final", "tasks", chat,
                                      {"text": render.tasks_digest(tasks, meeting)}, task_ids=[t.id for t in tasks])
            if settings["deadline_mode"] == "ask":
                for t in tasks:
                    if not t.deadline:
                        _ask_deadline(s, t, chat, digest.id)
        if orphan:
            text = "⚠️ <b>Задачи без получателя</b> (нет исполнителя или его Telegram):\n" + "\n".join(
                f"• {render.e(t.title)} — {render.e(t.assignee_name or 'не назначен')}" for t in orphan)
            for chat in settings.get("approver_chat_ids") or []:
                delivery.enqueue(s, m.id, "final", "orphan", chat, {"text": text})
        meeting.options = dict(meeting.options or {}, delivery_planned=True)
        s.commit()


def _ask_deadline(s, task: Task, chat: str, depends_on=None):
    buttons = [[{"text": "Сегодня", "callback_data": f"dl:{task.id}:d0"},
                {"text": "Завтра", "callback_data": f"dl:{task.id}:d1"}],
               [{"text": "3 рабочих дня", "callback_data": f"dl:{task.id}:b3"},
                {"text": "Неделя", "callback_data": f"dl:{task.id}:w1"}]]
    delivery.enqueue(s, task.meeting_id, "final", "deadline", chat,
                     {"text": f"⏳ Какой срок поставить по задаче «<b>{render.e(task.title)}</b>»?\n"
                      "Нажмите кнопку или ответьте сообщением: «до пятницы», «15.10», «через 5 дней».",
                      "buttons": buttons}, task_ids=[task.id], depends_on=depends_on)


def set_deadline(task_id: int, date: dt.date, source: str, chat_id=None):
    with SessionLocal() as s:
        if source == "default":
            changed = s.query(Task).filter_by(id=task_id, deadline=None).update(
                {Task.deadline: date, Task.deadline_source: source}, synchronize_session=False)
            if not changed:
                return None
        if chat_id is not None:
            employee = s.query(Employee).filter_by(telegram_chat_id=str(chat_id), active=True).first()
            task = s.get(Task, task_id)
            if not employee or not task or task.assignee_id != employee.id or not settings_store.get("allow_deadline_proposals"):
                return None
            if settings_store.for_meeting(task.meeting.options).get("deadline_mode") != "ask":
                return None
            changed = s.query(Task).filter_by(id=task_id, assignee_id=employee.id, deadline=None).update(
                {Task.deadline: date, Task.deadline_source: source}, synchronize_session=False)
            if not changed:
                return None
        t = s.get(Task, task_id)
        t.deadline, t.deadline_source = date, source
        if t.status == "awaiting_deadline":
            t.status = "sent"
        for r in s.query(DeadlineRequest).filter_by(task_id=task_id, resolved=False):
            r.resolved = True
        if t.bitrix_task_id:
            try:
                bitrix.update_deadline(t)
            except Exception as e:  # noqa: BLE001
                log.warning("bitrix update failed: %s", e)
        s.commit()
        return t.title


def reject(meeting_id: int, revision=None):
    with SessionLocal() as s:
        query = s.query(Meeting).filter_by(id=meeting_id, status="awaiting_approval")
        if revision is not None:
            query = query.filter(func.coalesce(Meeting.options["approval_revision"].as_integer(), 1) == revision)
        changed = query.update(
            {Meeting.status: "rejected", Meeting.progress: "Отклонено проверяющим"}, synchronize_session=False)
        if changed:
            s.query(Delivery).filter_by(meeting_id=meeting_id, phase="draft", status="pending").update(
                {Delivery.status: "cancelled"}, synchronize_session=False)
        s.commit()
        return bool(changed)


# ----------------------------------------------------------------------------- telegram updates
def _remember_chat(chat: dict, active: bool = True):
    with SessionLocal() as s:
        c = s.get(TelegramChat, str(chat["id"])) or TelegramChat(chat_id=str(chat["id"]))
        c.kind = chat.get("type", "")
        c.title = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
        c.username = chat.get("username") or ""
        c.active = active
        s.merge(c)
        s.commit()


def handle_update(u: dict):
    if userbot.ai_mode():
        return  # the bot is off in AI-employee mode: the Telegram account answers, see agent.py
    settings = settings_store.all_settings()
    if "my_chat_member" in u:
        st = u["my_chat_member"]["new_chat_member"]["status"]
        _remember_chat(u["my_chat_member"]["chat"], active=st not in ("left", "kicked"))
        return
    if "channel_post" in u:
        _remember_chat(u["channel_post"]["chat"])
        return
    if "callback_query" in u:
        return _handle_callback(u["callback_query"], settings)
    msg = u.get("message")
    if not msg:
        return
    chat = msg["chat"]
    _remember_chat(chat)
    text = (msg.get("text") or "").strip()
    cid = str(chat["id"])
    if text.startswith("/start") or text.startswith("/id"):
        with SessionLocal() as s:
            emp = s.query(Employee).filter_by(telegram_chat_id=cid).first()
        hello = f"Здравствуйте, {render.e(emp.name)}! " if emp else "Здравствуйте! "
        tg_safe(telegram.send_message, cid, hello + "Бот SYSAI подключён: сюда будут приходить отчёты и задачи.\n"
                f"Ваш chat_id: <code>{cid}</code>" + ("" if emp else " — администратор привяжет его в панели."))
        return
    if chat.get("type") != "private" or not text:
        return
    with SessionLocal() as s:
        q = s.query(DeadlineRequest).filter_by(chat_id=cid, resolved=False)
        reply_id = (msg.get("reply_to_message") or {}).get("message_id")
        if reply_id:
            req = q.filter_by(message_id=reply_id).first()
        else:
            requests = q.order_by(DeadlineRequest.id).limit(2).all()
            req = requests[0] if len(requests) == 1 else None
        task_id = req.task_id if req else None
    d = deadlines.parse(text)
    if settings.get("dialogue_enabled"):
        from . import conversations
        if conversations.accept(msg):
            return
    if not task_id:
        if d:
            tg_safe(telegram.send_message, cid, "Уточните, к какой задаче относится срок: ответьте на сообщение с вопросом по этой задаче.")
        return
    if not d:
        tg_safe(telegram.send_message, cid, "Не понял срок 🙏 Напишите, например: «до пятницы», «15.10» или «через 3 дня».")
        return
    title = set_deadline(task_id, d, "asked", chat_id=cid)
    if title is None:
        tg_safe(telegram.send_message, cid, "Срок не изменён. Его согласование требует проверки секретарём.")
        return
    tg_safe(telegram.send_message, cid, f"✅ Срок по задаче «{render.e(title)}»: <b>{deadlines.fmt(d)}</b>")


def _handle_callback(cb: dict, settings: dict):
    data = cb.get("data") or ""
    who = str(cb["from"]["id"])
    msg = cb.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", who))
    kind, _, rest = data.partition(":")
    if kind in ("ap", "rj"):
        raw_mid, _, raw_revision = rest.partition(":")
        mid = int(raw_mid)
        with SessionLocal() as s:
            m = s.get(Meeting, mid)
            if not m:
                return telegram.answer_callback(cb["id"], "Совещание не найдено")
            approvers = {str(x) for x in (m.options or {}).get("approver_chat_ids", settings.get("approver_chat_ids") or [])}
            revision = int((m.options or {}).get("approval_revision", 1))
        if who not in approvers and chat_id not in approvers:
            return telegram.answer_callback(cb["id"], "Нет прав на проверку")
        if not raw_revision or int(raw_revision) != revision:
            return telegram.answer_callback(cb["id"], "Черновик изменён — откройте новую версию")
        if kind == "ap":
            changed = submit_deliver(mid, allowed=("awaiting_approval",), revision=revision)
            telegram.answer_callback(cb["id"], "Отправка поставлена в очередь" if changed else "Уже обработано")
        else:
            changed = reject(mid, revision=revision)
            telegram.answer_callback(cb["id"], "Отклонено" if changed else "Уже обработано")
        if changed:
            tg_safe(telegram.edit_buttons, chat_id, msg.get("message_id"), None)
        return
    if kind == "dl":
        task_id, code = rest.split(":")
        if who != chat_id:
            return telegram.answer_callback(cb["id"], "Уточнение срока доступно в личном чате сотрудника")
        with SessionLocal() as s:
            req = s.query(DeadlineRequest).filter_by(task_id=int(task_id), chat_id=who,
                                                    message_id=msg.get("message_id"), resolved=False).first()
        if not req:
            return telegram.answer_callback(cb["id"], "Этот вопрос уже обработан или недоступен")
        base = deadlines.today()
        d = {"d0": base, "d1": base + dt.timedelta(days=1), "b3": deadlines.add_business_days(base, 3),
             "w1": base + dt.timedelta(weeks=1)}.get(code)
        if d:
            title = set_deadline(int(task_id), d, "asked", chat_id=who)
            if title is None:
                return telegram.answer_callback(cb["id"], "Срок не изменён — требуется согласование")
            telegram.answer_callback(cb["id"], "Срок сохранён")
            tg_safe(telegram.edit_buttons, chat_id, msg.get("message_id"), None)
            tg_safe(telegram.send_message, chat_id, f"✅ Срок по задаче «{render.e(title)}»: <b>{deadlines.fmt(d)}</b>")


def submit_deliver(meeting_id: int, allowed=("awaiting_approval", "rejected"), revision=None):
    # Only a transition explicitly originating in review is human approval.
    if not {"awaiting_approval", "rejected"}.intersection(allowed) and _hold_unapproved_review(meeting_id):
        return False
    with SessionLocal() as s:
        values = {Meeting.status: "delivery_queued", Meeting.error: ""}
        if "awaiting_approval" in allowed or "analyzing" in allowed:
            values[Meeting.approved_at] = now()
        query = s.query(Meeting).filter(Meeting.id == meeting_id, Meeting.status.in_(allowed))
        if revision is not None:
            query = query.filter(func.coalesce(Meeting.options["approval_revision"].as_integer(), 1) == revision)
        changed = query.update(
            values, synchronize_session=False)
        if changed:
            m = load(s, meeting_id)
            report_archive.ensure(s, m, settings_store.for_meeting(m.options), draft_revision=revision)
            s.query(Delivery).filter_by(meeting_id=meeting_id, phase="draft", status="pending").update(
                {Delivery.status: "cancelled"}, synchronize_session=False)
        s.commit()
    if not changed:
        return False
    dispatch_delivery(meeting_id)
    return True


def dispatch_delivery(meeting_id):
    if config.TESTING:
        _safe_deliver(meeting_id)
    else:
        POOL.submit(_safe_deliver, meeting_id)


def _safe_deliver(meeting_id: int):
    try:
        deliver(meeting_id)
    except Exception as e:  # noqa: BLE001
        log.exception("deliver failed")
        delivery.recover(meeting_id)
        _set(meeting_id, status="delivery_failed", progress="Ошибка доставки",
             error=str(e)[:300] if isinstance(e, voice.VoiceError) else "Не удалось завершить рассылку")


def retry_delivery(meeting_id):
    with SessionLocal() as s:
        m = s.get(Meeting, meeting_id)
        if not m or m.status not in ("delivery_failed", "delivery_retry", "awaiting_approval"):
            return False
        phase = "draft" if m.status == "awaiting_approval" else "final"
        s.query(Delivery).filter(Delivery.meeting_id == meeting_id, Delivery.phase == phase,
                                 Delivery.status.in_(("failed", "pending"))).update(
            {Delivery.status: "pending", Delivery.cycle_attempts: 0, Delivery.next_attempt_at: None}, synchronize_session=False)
        s.commit()
    if phase == "draft":
        delivery.flush(meeting_id, phase)
        return True
    return submit_deliver(meeting_id, allowed=("delivery_failed", "delivery_retry"))


def retry_due_deliveries():
    with SessionLocal() as s:
        drafts = [m.id for m in s.query(Meeting).filter_by(status="awaiting_approval")]
        finals = [m.id for m in s.query(Meeting).filter(Meeting.status.in_(("delivery_retry", "delivery_failed")))
                  if s.query(Delivery).filter(Delivery.meeting_id == m.id, Delivery.phase == "final",
                                             Delivery.status == "pending",
                                             Delivery.next_attempt_at <= now()).first()]
    for mid in drafts:
        delivery.flush(mid, "draft")
    for mid in finals:
        submit_deliver(mid, allowed=("delivery_retry", "delivery_failed"))


def resume_jobs():
    delivery.recover()
    with SessionLocal() as s:
        for m in s.query(Meeting).filter(Meeting.report.is_not(None)):
            _force_review_options(m)
        s.query(Meeting).filter_by(status="sending").update({Meeting.status: "delivery_queued"}, synchronize_session=False)
        s.commit()
        processing = []
        for m in s.query(Meeting).filter(Meeting.status.in_(("queued", "transcribing", "analyzing"))):
            if s.query(Delivery).filter_by(meeting_id=m.id, phase="final").first():
                # Existing final rows are authoritative, including sent/uncertain rows.
                m.status = "delivery_queued"
            elif s.query(Delivery).filter_by(meeting_id=m.id, phase="draft").first():
                m.status = "awaiting_approval"
            else:
                processing.append(m.id)
        s.commit()
        sending = [m.id for m in s.query(Meeting).filter_by(status="delivery_queued")]
        legacy_drafts = [m.id for m in s.query(Meeting).filter_by(status="awaiting_approval")
                         if "approval_revision" not in (m.options or {})
                         and not s.query(Delivery).filter_by(meeting_id=m.id, phase="draft").first()]
    for mid in processing:
        submit(mid)
    for mid in sending:
        _safe_deliver(mid) if config.TESTING else POOL.submit(_safe_deliver, mid)
    for mid in legacy_drafts:
        request_approval(mid)


# ----------------------------------------------------------------------------- background loops
def deadline_timeouts():
    settings = settings_store.all_settings()
    limit = now() - dt.timedelta(hours=float(settings["ask_timeout_hours"]))
    with SessionLocal() as s:
        reqs = s.query(DeadlineRequest).filter(DeadlineRequest.resolved.is_(False)).all()
        due = [(r.task_id, r.chat_id) for r in reqs if (r.asked_at if r.asked_at.tzinfo else
                                                       r.asked_at.replace(tzinfo=dt.timezone.utc)) < limit]
    for task_id, chat in due:
        d = deadlines.add_business_days(deadlines.today(), int(settings["default_deadline_days"]))
        title = set_deadline(task_id, d, "default")
        if title is None:
            continue
        tg_safe(telegram.send_message, chat, f"⏳ Ответа не было — поставил срок по умолчанию для «{render.e(title)}»: "
                                             f"<b>{deadlines.fmt(d)}</b>")


def mic_scan():
    """MOCK microphone: files dropped into MIC_INBOX_DIR are picked up when auto-ingest is on."""
    if not settings_store.get("auto_ingest"):
        return
    inbox = config.MIC_INBOX_DIR
    inbox.mkdir(parents=True, exist_ok=True)
    for f in sorted(inbox.iterdir()):
        if f.suffix.lower() in AUDIO_EXT and f.is_file():
            dst = config.DATA_DIR / "uploads" / f"mic_{int(time.time())}_{f.name}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            f.rename(dst)
            submit(create_meeting(f.name, str(dst), source="microphone"))


_WAKE = threading.Event()
_ACTIVITY = [time.time()]


def poke():
    """Something happened (a recording, a message): the background loop works at full speed for a while."""
    _ACTIVITY[0] = time.time()
    _WAKE.set()


def start_background():
    from . import (agent, bitrix_sync, calendars, cases, conversations, digest, doc_intake, doctext, entities, gdrive, keep_awake, mail, meeting_alerts,
                   memory, reminders, ticnote_ingest, speaker_id)
    from .net import mcp as net_mcp
    resume_jobs()
    conversations.recover()
    assistant.recover()
    cases.recover()

    def loop():
        time.sleep(config.STARTUP_DELAY)  # let the web server answer the platform's checks first
        while True:
            for fn in (speaker_id.purge_due_voice_samples, mic_scan, deadline_timeouts, retry_due_deliveries, conversations.run_pending, agent.run_pending,
                       assistant.run_pending, cases.run_due, mail.run_due, doctext.run_pending, doc_intake.run_pending, entities.run_pending, memory.refresh_vectors, meeting_alerts.run_due, reminders.run_due, userbot.watchdog, ticnote_ingest.scan, digest.run_due,
                       audio_archive.run_due, calendars.run_due, bitrix_sync.run_due, gdrive.run_due, keep_awake.run_due, net_mcp.send_held):
                try:
                    fn()
                except Exception:
                    log.exception("%s failed", fn.__name__)
            _WAKE.wait(30 if time.time() - _ACTIVITY[0] < 900 else 120)  # quieter when nothing has happened for a while
            _WAKE.clear()
    threading.Thread(target=loop, daemon=True, name="sysai-bg").start()
