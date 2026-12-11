"""AI employee's report settings reuse the existing digest scheduler."""
from . import settings_store


def current():
    return {key: settings_store.get('digest_' + key) for key in
            ('frequency', 'hour', 'minute', 'weekday', 'recipients')}


def clean(form, eligible_ids):
    if form.get('present_ai_report') != '1':
        return {}
    frequency = form.get('ai_report_frequency')
    if frequency not in ('off', 'daily', 'weekly'):
        raise ValueError('Выберите периодичность отчёта')
    try:
        hour, minute = map(int, str(form.get('ai_report_time', '')).split(':'))
        weekday = int(form.get('ai_report_weekday', '0'))
        recipients = sorted({int(value) for value in form.getlist('ai_report_recipients')})
    except (TypeError, ValueError):
        raise ValueError('Проверьте время, день недели и адресатов отчёта') from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= weekday <= 6):
        raise ValueError('Некорректное время или день недели отчёта')
    if not set(recipients).issubset(set(eligible_ids)):
        raise ValueError('Адресат отчёта должен быть активным сотрудником с Telegram')
    if frequency != 'off' and not recipients:
        raise ValueError('Выберите адресата отчёта, чтобы исключить отправку не тому человеку')
    return {'digest_frequency': frequency, 'digest_hour': hour, 'digest_minute': minute,
            'digest_weekday': weekday, 'digest_recipients': recipients}
