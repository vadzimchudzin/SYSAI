import io
import math
import struct
import wave

import pytest

from app import config, speaker_id
from app.db import Employee, EmployeeVoiceSample, SessionLocal


def sample_wav(seconds=8):
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        pcm = b"".join(struct.pack("<h", int(5000 * math.sin(2 * math.pi * 330 * i / 16000)))
                       for i in range(seconds * 16000))
        wav.writeframes(pcm)
    return out.getvalue()


def test_manual_voice_upload_is_consent_tagged_and_encrypted(monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY", "long-stable-voice-test-secret")
    monkeypatch.setattr(speaker_id, "embed_pending_sample", lambda session, row: False)
    raw = sample_wav()
    with SessionLocal() as session:
        employee = Employee(name="Сотрудник с голосовым образцом")
        session.add(employee)
        session.flush()
        row = speaker_id.store_manual_sample(
            session, employee_id=employee.id, raw_audio=raw, confirmed_by="admin-1")
        session.commit()
        assert row.source_kind == "manual" and row.source_meeting_id is None
        assert row.confirmed_by == "admin-1" and row.consent_at is not None
        assert row.embedding_status == "pending"
        assert row.encrypted_audio != raw
        assert speaker_id.decrypt_sample_audio(row).startswith(b"RIFF")


def test_manual_voice_upload_rejects_duplicate_audio(monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY", "long-stable-voice-test-secret")
    monkeypatch.setattr(speaker_id, "embed_pending_sample", lambda session, row: False)
    raw = sample_wav()
    with SessionLocal() as session:
        employee = Employee(name="Другой сотрудник с голосом")
        session.add(employee)
        session.flush()
        speaker_id.store_manual_sample(session, employee_id=employee.id, raw_audio=raw, confirmed_by="admin-1")
        session.commit()
        with pytest.raises(speaker_id.SpeakerIdentityError, match="уже загружен"):
            speaker_id.store_manual_sample(session, employee_id=employee.id, raw_audio=raw, confirmed_by="admin-1")


def test_voice_profile_upload_route_requires_consent_and_saves_audio(client, monkeypatch):
    monkeypatch.setattr(speaker_id, "embed_pending_sample", lambda session, row: False)
    with SessionLocal() as session:
        employee = Employee(name="Загрузка голосового профиля")
        session.add(employee)
        session.commit()
        employee_id = employee.id

    raw = sample_wav()
    refused = client.post(f"/employees/{employee_id}/voice-samples/upload",
                          files={"sample": ("voice.wav", raw, "audio/wav")}, follow_redirects=False)
    assert refused.status_code == 303
    with SessionLocal() as session:
        assert session.query(EmployeeVoiceSample).filter_by(employee_id=employee_id).count() == 0

    response = client.post(f"/employees/{employee_id}/voice-samples/upload",
                           data={"consent": "yes"},
                           files={"sample": ("voice.wav", raw, "audio/wav")}, follow_redirects=False)
    assert response.status_code == 303 and "voice_msg=" in response.headers["location"]
    with SessionLocal() as session:
        row = session.query(EmployeeVoiceSample).filter_by(employee_id=employee_id).one()
        assert row.source_kind == "manual" and row.source_meeting_id is None
        assert row.confirmed_by and row.consent_at and row.embedding_status == "pending"
        assert speaker_id.decrypt_sample_audio(row).startswith(b"RIFF")


def test_waveform_only_renders_for_visible_unexpired_sample(client, monkeypatch):
    import datetime as dt
    from app.db import now

    monkeypatch.setattr(speaker_id, 'embed_pending_sample', lambda session, row: False)
    with SessionLocal() as session:
        employee = Employee(name='Waveform fixture')
        session.add(employee)
        session.flush()
        eid = employee.id
        row = speaker_id.store_manual_sample(session, employee_id=eid, raw_audio=sample_wav(), confirmed_by='admin')
        row.embedding_status = 'ready'
        row.waveform_data = [0.5]
        session.commit()
        sid = row.id
    url = f'/employees?edit={eid}&tab=voice'
    page = client.get(url)
    assert 'class="emp-sample-waveform"' in page.text and 'height: 14px' in page.text
    for owner, expiry in [('user:999999', now() + dt.timedelta(days=1)), ('', now() - dt.timedelta(days=1))]:
        with SessionLocal() as session:
            row = session.get(EmployeeVoiceSample, sid)
            row.access_owner, row.expires_at = owner, expiry
            session.commit()
        assert 'class="emp-sample-waveform"' not in client.get(url).text
