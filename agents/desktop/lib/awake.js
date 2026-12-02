'use strict';
// Компьютер не засыпает, пока агент работает. Раньше Windows уводила ПК в сон посреди хода: связь с моделью рвалась,
// ход кончался ошибкой, и агент стоял до утра. Пока идёт ход агента или рой — держим блокировку сна (Electron
// powerSaveBlocker 'prevent-app-suspension': экран гаснет как обычно, а ПК не засыпает). Когда ПК всё же проснулся
// (крышка ноутбука, ручной сон) — окно узнаёт об этом (onResume) и продолжает прерванный разговор само.
// Без Electron в тестах: blocker и monitor подставляются.

class Awake {
  constructor({ blocker, monitor, log = () => {} } = {}) {
    this.blocker = blocker;
    this.log = log;
    this.id = null;
    this.reasons = new Set();
    this.listeners = new Set();
    if (monitor && typeof monitor.on === 'function') {
      monitor.on('resume', () => this._wake('resume'));
      monitor.on('unlock-screen', () => this._wake('unlock'));
      monitor.on('suspend', () => this.log('сон: компьютер засыпает', this.busy ? `(агент работает: ${[...this.reasons].join(', ')})` : ''));
    }
  }

  get busy() {
    return this.reasons.size > 0;
  }

  get blocking() {
    return this.id != null;
  }

  // reason — 'turn' (ход агента), 'swarm' (рой в фоне); on — работает ли он сейчас
  set(reason, on) {
    const key = String(reason || 'turn');
    if (on) this.reasons.add(key);
    else this.reasons.delete(key);
    this._apply();
    return this.busy;
  }

  _apply() {
    if (!this.blocker) return;
    if (this.busy && this.id == null) {
      try {
        this.id = this.blocker.start('prevent-app-suspension');
        this.log('сон: запрещён, пока агент работает');
      } catch (err) {
        this.log('сон: не удалось запретить', err.message || String(err));
      }
    } else if (!this.busy && this.id != null) {
      try {
        if (this.blocker.isStarted(this.id)) this.blocker.stop(this.id);
      } catch { /* блокировка уже снята */ }
      this.id = null;
      this.log('сон: снова разрешён');
    }
  }

  onWake(fn) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  _wake(why) {
    this.log(`сон: компьютер проснулся (${why})`);
    for (const fn of this.listeners) {
      try { fn({ why, at: Date.now() }); } catch { /* слушатель не должен ронять остальных */ }
    }
  }

  stop() {
    this.reasons.clear();
    this._apply();
  }
}

module.exports = { Awake };
