"""Ladder source: the text the agent writes for a drawn POU, and back.

A POU that Machine Expert keeps as a ladder is written in the folder as a `.st` file whose body is a marked
block (the declaration above it is the usual ST declaration):

    PROGRAM Main
    VAR
        TON_1 : TON;
    END_VAR
    {LD}
    (* Пуск нории *)
    BUTTON_NORIA_1 AND NOT AZ_NORIA_1 -> M_NORIA_1
    (TON_1.Q OR HMI_START) AND NOT AZ_NORIA_1 -> (S) M_RUN
    TON_1(IN := RR AND NOT HAND_MODE, PT := T#1S) -> START
    {/LD}

One line — one rung; the comment line above a rung (or `(* … *)` at its end) becomes the network comment.
`->` separates the condition from what the rung writes; several coils after `->` share the rung's rail and
are separated by commas. Coil prefixes: `(S)` set, `(R)` reset, `(N)` negated. `AND` is a series connection,
`OR` a parallel one — mixing them in one level without brackets is refused, as a ladder cannot draw it.
`NOT` negates the term after it; `TON_1.Q` is a normal operand. A call `NAME(pin := …)` is a box (a function
block when it has an instance), its result is `NAME.Q` or what the box writes on its right side.

The rungs come out as the tree `meld.build` writes into the `.project`.
"""
import re

import meld
import meldtyped

_COMMENT = re.compile(r'\(\*.*?\*\)', re.S)


class LdSourceError(ValueError):
    pass


class LdUnsupported(LdSourceError):
    """The body holds an element the ladder text cannot say (a short-circuit parallel, a mux — what the
    program's optimizer builds itself). Such a POU is read and kept, but not written out as text."""


def _tokens(line, where):
    """Split a rung. An operand is free text up to a space, a bracket, a comma or `:=` — the engineer writes
    `TIMER_START*T#1S` and `TON_1.Q` as they are, and the text goes into the object unchanged."""
    out, i = [], 0
    while i < len(line):
        ch = line[i]
        if ch.isspace():
            i += 1
            continue
        if line.startswith('(*', i):
            raise LdSourceError(f'{where}: комментарий посреди строки — только в конце')
        if line.startswith('->', i):
            out.append(('arrow', '->'))
            i += 2
            continue
        if line.startswith(':=', i):
            out.append(('assign', ':='))
            i += 2
            continue
        flag = re.match(r'\((?:S|R|N|s|r|n)\)', line[i:])
        if flag:
            out.append(('flag', flag.group().upper()))
            i += len(flag.group())
            continue
        if ch in '(),':
            out.append(({'(' : 'paren', ')': 'paren', ',': 'comma'}[ch], ch))
            i += 1
            continue
        j = i
        while j < len(line) and not line[j].isspace() and line[j] not in '(),' and not line.startswith(':=', j) \
                and not line.startswith('->', j):
            j += 1
        out.append(('word', line[i:j]))
        i = j
    return out


class _P:
    def __init__(self, toks, where):
        self.t, self.i, self.where = toks, 0, where

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, kind=None):
        k, v = self.peek()
        if k is None or (kind and k != kind):
            raise LdSourceError(f'{self.where}: ожидалось {kind or "значение"}, а стоит «{v}»')
        self.i += 1
        return v

    def word_upper(self):
        k, v = self.peek()
        return v.upper() if k == 'word' else None

    def expr(self):
        """term (AND|OR term)* — one level of one kind only."""
        items, op = [self.term()], None
        while True:
            w = self.word_upper()
            if w not in ('AND', 'OR'):
                break
            self.take()
            if op and op != w:
                raise LdSourceError(f'{self.where}: AND и OR на одном уровне без скобок — '
                                    f'лadder так не рисуется, поставьте скобки')
            op = w
            items.append(self.term())
        if op == 'AND':
            return ('and', items) if len(items) > 1 else items[0]
        if op == 'OR':
            return ('or', items) if len(items) > 1 else items[0]
        return items[0]

    def term(self):
        w = self.word_upper()
        if w == 'NOT':
            self.take()
            inner = self.term()
            if inner[0] == 'var':
                return ('not', inner[1])
            return ('box', {'type': 'NOT', 'call': 'Not', 'inputs': [inner]})
        return self.atom()

    def atom(self):
        k, v = self.peek()
        if k == 'paren' and v == '(':
            self.take()
            e = self.expr()
            if self.peek() != ('paren', ')'):
                raise LdSourceError(f'{self.where}: не закрыта скобка')
            self.take()
            return e
        if k != 'word':
            raise LdSourceError(f'{self.where}: ожидался операнд, а стоит «{v}»')
        name = self.take()
        if self.peek() == ('paren', '('):
            self.take()
            inputs, pins = [], []
            if self.peek() != ('paren', ')'):
                while True:
                    k2, v2 = self.peek()
                    pin = None
                    if k2 == 'word' and self.i + 1 < len(self.t) and self.t[self.i + 1][0] == 'assign':
                        pin = self.take()
                        self.take('assign')
                    inputs.append(self.expr())
                    pins.append(pin)
                    if self.peek() == ('comma', ','):
                        self.take()
                        continue
                    break
            if self.peek() != ('paren', ')'):
                raise LdSourceError(f'{self.where}: не закрыт вызов {name}(')
            self.take()
            return ('box', {'type': name, 'instance': name if any(pins) else None,
                            # positional arguments keep their empty slot: `F(A, IN2 := B)` — IN2 is B, not A
                            'pins': pins if any(pins) else [],
                            'inputs': inputs})
        up = name.upper()
        if up in ('TRUE', 'FALSE'):
            return ('const', up == 'TRUE')
        return ('var', name)


def parse(text):
    """Ladder text -> networks (see `meld`). Raises `LdSourceError` with the line that does not parse."""
    if meldtyped.is_typed(text):
        try:
            return meldtyped.loads(text)
        except meldtyped.TypedLDError as exc:
            raise LdSourceError(str(exc)) from exc
    networks, pending = [], None
    for no, raw in enumerate((text or '').replace('\r\n', '\n').split('\n'), 1):
        line, where = raw.strip(), f'строка {no}'
        if not line:
            continue
        # a comment on its own (or at the end of a rung) becomes the comment of the rung
        found = re.findall(r'\(\*(.*?)\*\)', line, re.S)
        if found:
            text_c = ' '.join(' '.join(x.split()) for x in found)
            line = re.sub(r'\(\*.*?\*\)', ' ', line, flags=re.S).strip()
            if pending is None:
                pending = {'comment': text_c}
            else:
                pending['comment'] = (pending.get('comment', '') + ' ' + text_c).strip()
            if not line:
                continue
        toks = _tokens(line, where)
        if not toks:
            continue
        # split at the arrow
        arrow = next((i for i, (k, _) in enumerate(toks) if k == 'arrow'), None)
        if arrow is None:
            raise LdSourceError(f'{where}: нет «->» (что пишет цепь)')
        p = _P(toks[:arrow], where)
        expr = p.expr() if p.t else None
        if p.i != len(p.t):
            raise LdSourceError(f'{where}: лишнее после условия цепи: «{p.t[p.i][1]}»')
        coils, p = [], _P(toks[arrow + 1:], where)
        while p.i < len(p.t):
            bits = None
            k, v = p.peek()
            if k == 'flag':
                bits = v.upper()
                p.take()
            var = p.take('word')
            coils.append({'var': var,
                          'flags': {'(S)': 'set', '(R)': 'reset'}.get(bits),
                          'negated': bits == '(N)', 'expr': expr})
            if p.peek() == ('comma', ','):
                p.take()
                continue
            break
        if p.i != len(p.t):
            raise LdSourceError(f'{where}: лишнее после катушки: «{p.t[p.i][1]}» — катушки разделяются запятой')
        # `->` without a coil is a network that writes nothing: Machine Expert keeps such networks too
        net = {'coils': coils}
        if pending and pending.get('comment'):
            net['comment'] = pending['comment']
        networks.append(net)
        pending = None
    if pending:
        raise LdSourceError('комментарий в конце блока относится к цепи, которой нет')
    return networks


# ---- back to text ---------------------------------------------------------------------------------------
def _has_raw(t):
    if isinstance(t, tuple):
        if t[0] == 'raw':
            return True
        return any(_has_raw(x) for x in t[1:] if isinstance(x, (tuple, list, dict)))
    if isinstance(t, list):
        return any(_has_raw(x) for x in t)
    if isinstance(t, dict):
        # a box spec: a raw element on one of its inputs is still raw
        return any(_has_raw(x) for x in t.values() if isinstance(x, (tuple, list, dict)))
    return False


def _expr_text(t):
    if t is None:
        return ''
    if not isinstance(t, tuple):
        return str(t)
    k = t[0]
    if k in ('var', 'value'):
        return t[1]
    if k == 'not':
        return f'NOT {t[1]}'
    if k == 'const':
        return 'TRUE' if t[1] else 'FALSE'
    if k == 'edge':
        raise LdUnsupported(f'контакт по фронту «{t[1]}» лестница текстом не выражает — блок остаётся как есть')
    if k == 'rail':
        return ''
    if k in ('and', 'or'):
        joiner = ' AND ' if k == 'and' else ' OR '
        parts = []
        for x in t[1]:
            s = _expr_text(x)
            parts.append(f'({s})' if isinstance(x, tuple) and x[0] in ('and', 'or') and x[0] != k else s)
        return joiner.join(parts)
    if k == 'box':
        s = t[1]
        pins, inputs = s.get('pins') or (), s.get('inputs') or ()
        args = []
        for i, x in enumerate(inputs):
            if x is None:
                continue
            body = _expr_text(x)
            if not body:
                continue
            pin = pins[i] if i < len(pins) else None
            args.append(f'{pin} := {body}' if pin else body)
        head_name = s.get('instance') or s['type']
        # a call keeps its brackets even without arguments: `F` alone would read back as a contact
        head = f"{head_name}({', '.join(args)})"
        who = s.get('instance') or s['type']
        if s.get('bits'):
            raise LdUnsupported(f"у блока «{who}» отрицание или фронт на самом блоке — "
                                f"лестница текстом этого не выражает, блок остаётся как есть")
        if s.get('en') is not None or s.get('eno') is not None:
            raise LdUnsupported(f"у блока «{who}» подключены EN / ENO — лестница текстом их не выражает, "
                                f"блок остаётся как есть")
        if any(o for o in (s.get('outputs') or ())):
            # `BOX(...) AND OUT` reads back as a contact OUT, and the box stops writing it
            raise LdUnsupported(f"у блока «{who}» подключены выходы — лестница текстом не выражает, что блок "
                                f"пишет справа, блок остаётся как есть")
        return head
    return '(* элемент, которого нет в тексте *)'


def render(networks):
    """Networks -> ladder text (what a `.st` body holds between `{LD}` and `{/LD}`).

    A network of Machine Expert may hold several rungs with different conditions; in the text every one of them
    is a line of its own, the network comment stays above the first.
    """
    if any('call' in net for net in networks):
        try:
            return meldtyped.dumps(meldtyped.from_readback(networks))
        except meldtyped.TypedLDError as exc:
            raise LdUnsupported(str(exc)) from exc
    lines = []
    for net in networks:
        if net.get('out_commented'):
            raise LdUnsupported(f"сеть «{net.get('comment') or net.get('id') or ''}» отключена — лестница текстом "
                                f"этого не выражает, блок остаётся как есть")
        coils = net.get('coils') or []
        if not coils:
            if net.get('comment'):
                lines.append(f"(* {' '.join(str(net['comment']).split())} *)")
            lines.append('->')
            continue
        groups = []
        for c in coils:
            for g in groups:
                if g[0] == c.get('expr'):
                    g[1].append(c)
                    break
            else:
                groups.append((c.get('expr'), [c]))
        for i, (expr, group) in enumerate(groups):
            if _has_raw(expr):
                raise LdUnsupported(f"в цепи «{net.get('comment') or group[0]['var']}» есть элемент, которого "
                                    f"лестница текстом не выражает (собранная программой перемычка) — "
                                    f"этот блок остаётся как есть")
            if i == 0 and net.get('comment'):
                lines.append(f"(* {' '.join(str(net['comment']).split())} *)")
            parts = []
            for c in group:
                if c.get('flags') in ('jump', 'return'):
                    raise LdUnsupported(f"катушка «{c['var']}» — переход или возврат, лестница текстом их не "
                                        f"выражает, блок остаётся как есть")
                prefix = {'set': '(S) ', 'reset': '(R) '}.get(c.get('flags')) or ''
                if c.get('negated'):
                    prefix = '(N) '
                parts.append(f"{prefix}{c['var']}")
            text = _expr_text(expr)
            lines.append(f"{text} -> {', '.join(parts)}" if text else f"-> {', '.join(parts)}")
    return '\n'.join(lines)


def build_networks(text):
    """Ladder text -> the bodies `meld.build` takes (a thin alias kept for callers that want one call)."""
    return parse(text)
