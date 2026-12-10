"""Ladder (LD) bodies of a Machine Expert `.project`: read them as rungs and write them from rungs.

The object model is the one the program itself uses: `NWLObject.plugin.dll` 4.2.0.0 (CODESYS 3.5.19.40) taken
from the Machine Expert 2.2 folder, decompiled, and checked field by field against four projects of the
customer ("Родина", "Достоево", "Вульковский рассвет", "Терра-Ностра" — 56 ladder POUs).

    LD body        25e509de-…  NetworkListComment, DefaultViewMode, NetworkList, BranchCounter, ValidIds
    network        d9a99d73-…  ILActive, FBDValid, ILValid, ILLines, Comment, Title, Label, OutCommented,
                               NetworkItems, Connectors, Id
    coil (Assign)  9873c309-…  OutputItems, Flags, RValue, Id
    box            acfc6f68-…  BoxType, Instance, OutputItems, Flags, InputFlags, InputItems, InputParam,
                               OutputParam, CallType, EN, ENO, Id
    contact        9de7f100-…  Operand, Id                    (BoxTreeOperand — an operand in the tree)
    operand        c9b2f165-…  Operand, Type, Comment, SymbolComment, Address, Flags, LValue, Boolean,
                               IsInstance, Id
    branch         b1d55618-…  VarId, Input, Id               (BoxTreeDemux — the rail and branch points)
    flags          668066f2-…  Flags, Fixed, Extensible
    output list    f40d3e09-…  OutputItems
    pins           71496971-…  Names, Types
    short circuit  827b9ec2-…  Trees, Input, Mode, Id         (BoxTreeParallel)

Three facts that make a writer possible:

* `Flags.Flags` is a bit set (`Flags.cs`): 1 negation, 2 set `(S)`, 3 reset `(R)`, 4 jump, 8 return,
  16 rising edge, 32 falling edge. A normal coil is 0, a negated contact is 1.
* `VarId` is **not** a variable: it numbers a branch (the program declares a hidden `__B<VarId> : __LAZY`
  for the compile) and renumbers the whole network itself (`NWLImplementationObject.UpdateBranchVarIds`,
  `NWLBranchReferenceFinder`). Equal `VarId` means "same branch": that is how several coils of one rung share
  the power rail. The writer only has to keep them consistent and set `BranchCounter` past the last one.
* `Id` is a `long` allocated by the POU's `UniqueIdGenerator` (`NWLItemIdGeneratorInitalizer` calls
  `Use(id)` for every id already in the body). New ids therefore start above the counter, and the counter
  ends at the last one used.

A rung is a series chain (`AND` box), a parallel group an `OR` box — exactly what Machine Expert writes. A
contact is a `BoxTreeOperand` holding an `Operand`; its text is the operand expression as the engineer typed it
(`x0_8`, `TON_1.Q`, `%MX458.13`), so negation lives in `Flags`, not in the text.

    rungs = [{'comment': 'Пуск нории',
              'coils': [{'var': 'M_NORIA_1', 'expr': ('and', [('var', 'BUTTON_NORIA_1'),
                                                              ('not', 'AZ_NORIA_1')])}]}]
    impl, next_id = meld.build(rungs)
"""
import mearchive as M

# ---- types (TypeGuid of the classes in NWLObject.plugin.dll) ---------------------------------------------
T_LD = '25e509de-33d4-4447-93f8-c9e4ea381c8b'
T_NETWORK = 'd9a99d73-b633-47db-b876-a752acb25871'
T_ASSIGN = '9873c309-1f09-4ebf-9078-42d8057ef11b'
T_BOX = 'acfc6f68-8e3a-4af5-bf81-3dd512095a46'
T_CONTACT = '9de7f100-1b87-424c-a62e-45b0cfc85ed2'
T_OPERAND = 'c9b2f165-48a2-4a45-8326-3952d8a3d708'
T_BRANCH = 'b1d55618-017c-4bc5-990a-55c2f27d9d3a'
T_FLAGS = '668066f2-6069-46b3-8962-8db8d13d7db2'
T_OUTLIST = 'f40d3e09-c02c-4522-a88c-dac23558cfc4'
T_PINS = '71496971-9e0c-4677-a832-b9583b571130'
T_PARALLEL = '827b9ec2-2032-40da-9f4e-7670ca2d55a8'
T_TERMINATOR = '5f9848d3-568d-4cc5-9e31-8e28e9607ff1'

C_CALL = '{bffb3c53-f105-4e85-aba2-e30df579d75f}'     # BoxCallType
C_PARALLEL_MODE = '{3b9474d0-c98b-4935-8ce5-65f06808350d}'

# ---- flags -----------------------------------------------------------------------------------------------
NEG, SET, RESET, JUMP, RETURN, RISING, FALLING = 1, 2, 3, 4, 8, 16, 32

# BoxType -> CallType, as the program writes it (the rest are function blocks and function calls)
CALL_TYPES = {'AND': 'And', 'OR': 'Or', 'EQ': 'Eq', 'NE': 'Ne', 'GE': 'Ge', 'GT': 'Gt', 'LE': 'Le', 'LT': 'Lt',
              'ADD': 'Add', 'SUB': 'Sub', 'MUL': 'Mul', 'DIV': 'Div', 'MOD': 'Mod', 'MOVE': 'Move',
              'NOT': 'Not', 'XOR': 'Xor', 'SEL': 'FunctionBlock'}


class LdError(ValueError):
    pass


class Ids:
    """The POU's id counter (`UniqueIdGenerator`): every element takes the next number."""

    __slots__ = ('n',)

    def __init__(self, start=1):
        self.n = int(start)

    def take(self):
        v = self.n
        self.n += 1
        return v


# ---- small objects ---------------------------------------------------------------------------------------
def _coll(items, fmt=M.F_HOM_LIST_TI):
    """A list the way Machine Expert stores it: a TI list carries one element tag (an object, possibly null) and
    the heterogeneous one tags every item itself."""
    items = list(items)
    if fmt == M.F_HET_LIST_TI:
        return M.Coll(fmt, None, None, items)
    return M.Coll(fmt, None, (M.F_ARCHIVABLE, None) if items else (M.F_NULL, None), items)


def _strlist(items):
    return M.Coll(M.F_HOM_LIST_TI, None, (M.F_STRING, None), list(items))


def _flags(bits=0, fixed=False, extensible=False):
    return M.Obj(T_FLAGS, [('Flags', M.F_INT, None, int(bits)),
                           ('Fixed', M.F_BOOL, None, bool(fixed)),
                           ('Extensible', M.F_BOOL, None, bool(extensible))])


def _pins(names=(), types=()):
    return M.Obj(T_PINS, [
        ('Names', M.F_HOM_LIST_TI, None, _strlist(names)),
        ('Types', M.F_HOM_LIST_TI, None, _strlist(types)),
    ])


def _outlist(items, fmt=M.F_HOM_LIST_TI):
    return M.Obj(T_OUTLIST, [('OutputItems', fmt, None, _coll(items, fmt))])


def _operand(name, type_='BOOL', *, lvalue=False, boolean=True, instance=False, bits=0, fixed=True,
             comment='', symbol='', address='', id_=0):
    """The operand of a contact, a coil or a box pin: the text as the engineer wrote it."""
    return M.Obj(T_OPERAND, [
        ('Operand', M.F_STRING, None, name),
        ('Type', M.F_STRING, None, type_ or ''),
        ('Comment', M.F_STRING, None, comment or ''),
        ('SymbolComment', M.F_STRING, None, symbol or ''),
        ('Address', M.F_STRING, None, address or ''),
        ('Flags', M.F_ARCHIVABLE, None, _flags(bits, fixed)),
        ('LValue', M.F_BOOL, None, bool(lvalue)),
        ('Boolean', M.F_BOOL, None, bool(boolean)),
        ('IsInstance', M.F_BOOL, None, bool(instance)),
        ('Id', M.F_UINT, None, int(id_)),
    ])


def _contact(name, *, negated=False, edge=None, type_='BOOL', id_, opid, comment='', symbol=''):
    """A contact: BoxTreeOperand around an Operand. Edge 16/32 — `P`/`N` contact."""
    bits = (NEG if negated else 0) | (edge or 0)
    return M.Obj(T_CONTACT, [
        ('Operand', M.F_ARCHIVABLE, None,
         _operand(name, type_, boolean=type_ == 'BOOL', bits=bits, fixed=True, comment=comment, symbol=symbol, id_=opid)),
        ('Id', M.F_UINT, None, int(id_)),
    ])


def _branch(var_id, id_, input_=None):
    """BoxTreeDemux: the left rail (`Input` empty) or a branch point that feeds `Input` onward."""
    return M.Obj(T_BRANCH, [('VarId', M.F_INT, None, int(var_id)),
                            ('Input', M.F_NULL, None, input_),
                            ('Id', M.F_UINT, None, int(id_))])


def _box_enable_tag(value):
    # Donor projects use BOOL flags (including explicit FALSE), not an enable
    # condition tree. Retain legacy archivable values if a reader supplied one.
    return M.F_BOOL if isinstance(value, bool) else (M.F_NULL if value is None else M.F_ARCHIVABLE)


def _box(box_type, *, id_, opid, instance=None, instance_type='', call_type=None, inputs=(), params=(),
         outputs=(), en=None, eno=None, out_id=0, bits=0, fixed=False, output_types=(), out_params=(), output_ids=(), standalone=False):
    """A box: an operator (AND, MOVE, GE…) or a function block call (TON, FB_Transport…).

    `inputs` — trees, one per pin, `None` for an unconnected pin; `params` — `(names, types)` of the pins;
    `outputs` — the texts a box writes on its right side; `instance` — the instance the call works on.
    """
    names, types = params if params else ((), ())
    out_types = list(output_types or ())
    out_ops = [None if not o else _operand(o, (out_types[i] if i < len(out_types) and out_types[i] else 'BOOL'),
                                           lvalue=True, boolean=not standalone, id_=output_ids[i] if output_ids else out_id)
               for i, o in enumerate(outputs)]
    out_names, out_ptypes = out_params if out_params else ((), ())
    return M.Obj(T_BOX, [
        ('BoxType', M.F_STRING, None, box_type),
        ('Instance', M.F_ARCHIVABLE, None,
         _operand(instance or '', instance_type or '', lvalue=False, boolean=False, instance=True, id_=opid)),
        ('OutputItems', M.F_ARCHIVABLE, None, _outlist(out_ops, M.F_HET_LIST_TI if standalone else M.F_HOM_LIST_TI)),
        ('Flags', M.F_ARCHIVABLE, None, _flags(bits, fixed)),
        ('InputFlags', M.F_NULL, None, None),
        ('InputItems', M.F_HET_LIST_TI if standalone else M.F_HOM_LIST_TI, None,
         _coll(inputs, M.F_HET_LIST_TI if standalone else M.F_HOM_LIST_TI)),
        ('InputParam', M.F_ARCHIVABLE, None, _pins(names, types)),
        ('OutputParam', M.F_ARCHIVABLE, None, _pins(out_names, out_ptypes)),
        ('CallType', M.F_TYPECONVERTER, C_CALL,
         M.Prim(M.F_TYPECONVERTER, call_type or CALL_TYPES.get(box_type.upper(), 'FunctionBlock'), C_CALL)),
        ('EN', _box_enable_tag(en), None, en),
        ('ENO', _box_enable_tag(eno), None, eno),
        ('STSnippet', M.F_NULL, None, None),
        ('ContainsExtensibleInputs', M.F_BOOL, None, False),
        ('ProvidesSTSnippet', M.F_BOOL, None, False),
        ('Id', M.F_UINT, None, int(id_)),
    ])


def _assign(var, type_, rvalue, *, id_, opid, bits=0, comment='', symbol=''):
    """A coil: what is written on the right of the rung, and the tree that drives it."""
    return M.Obj(T_ASSIGN, [
        ('OutputItems', M.F_ARCHIVABLE, None,
         _outlist([_operand(var, type_, lvalue=True, bits=0, fixed=True, comment=comment, symbol=symbol,
                            id_=opid)])),
        ('Flags', M.F_ARCHIVABLE, None, _flags(bits, False)),
        ('RValue', M.F_ARCHIVABLE, None, rvalue),
        ('Id', M.F_UINT, None, int(id_)),
    ])


# ---- rungs to objects ------------------------------------------------------------------------------------
class _Net:
    """One network while it is being written: the tree builders share the id counter and the branch counter."""

    def __init__(self, ids: Ids, branch):
        self.ids, self.branch = ids, branch
        self.rail = int(branch)

    def tree(self, t, *, standalone=False):
        """A tree of the IR: ('var', name) / ('not', name) / ('and', [...]) / ('or', [...]) / ('const', True)
        / ('box', spec) / ('edge', name, 16|32) / ('raw', object)."""
        if isinstance(t, M.Obj):
            return t
        if not isinstance(t, (tuple, list)) or not t:
            raise LdError(f'не дерево LD: {t!r}')
        kind = t[0]
        if kind == 'raw':
            return t[1]
        if kind == 'rail':
            return _branch(self.rail, self.ids.take())
        if kind == 'const':
            return _contact('TRUE' if t[1] else 'FALSE', type_='BOOL', id_=self.ids.take(),
                            opid=self.ids.take())
        if kind == 'value':
            return _contact(t[1], type_=t[2], id_=self.ids.take(), opid=self.ids.take())
        if kind == 'var':
            return _contact(t[1], id_=self.ids.take(), opid=self.ids.take())
        if kind == 'not':
            return _contact(t[1], negated=True, id_=self.ids.take(), opid=self.ids.take())
        if kind == 'edge':
            return _contact(t[1], edge=t[2], id_=self.ids.take(), opid=self.ids.take())
        if kind in ('and', 'or'):
            items = [self.tree(x) for x in t[1]]
            if len(items) == 1:
                return items[0]
            return _box(kind.upper(), id_=self.ids.take(), opid=self.ids.take(),
                        call_type='And' if kind == 'and' else 'Or', inputs=items)
        if kind == 'box':
            spec = dict(t[1])
            inputs = [None if x is None else self.tree(x) for x in spec.get('inputs', ())]
            outputs = spec.get('outputs', ())
            output_ids = [self.ids.take() if output else 0 for output in outputs] if standalone else ()
            # a positional argument has no pin name in the text: its slot is kept empty, not dropped
            params = ([p or '' for p in spec.get('pins', ())], spec.get('pin_types', ()))
            return _box(spec['type'], id_=self.ids.take(), opid=self.ids.take(),
                        instance=spec.get('instance'), instance_type=spec.get('instance_type', ''),
                        call_type=spec.get('call'), inputs=inputs, params=params,
                        outputs=outputs, en=spec.get('en'), eno=spec.get('eno'),
                        output_ids=output_ids, standalone=standalone,
                        bits=spec.get('bits', 0), output_types=spec.get('output_types', ()),
                        out_params=(spec.get('out_pins', ()), spec.get('out_pin_types', ())))
        raise LdError(f'вид дерева LD не известен: {kind!r}')

    def network(self, spec):
        comment = spec.get('comment') or ''
        title = spec.get('title') or ''
        label = spec.get('label') or ''
        coils = spec.get('coils') or []
        if not coils and spec.get('expr') is not None:
            coils = [spec]
        rail = self.rail = self.branch
        self.branch += 1
        call = spec.get('call')
        if call is not None:
            if coils or call[0] != 'box':
                raise LdError('A standalone LD box must occupy its own network')
            items = [self.tree(call, standalone=True)]
        else:
            items = [_branch(rail, self.ids.take())]
        for c in coils:
            expr = c.get('expr')
            tree = self.tree(expr) if expr is not None else _branch(rail, self.ids.take())
            if isinstance(tree, M.Obj) and tree.type_guid not in (T_BRANCH,):
                # every rung starts at the rail: series of one contact still hangs on the branch
                if tree.type_guid == T_BOX and tree['BoxType'] in ('AND', 'OR'):
                    tree['InputItems'].items.insert(0, _branch(rail, self.ids.take()))
                else:
                    outer = _box('AND', id_=self.ids.take(), opid=self.ids.take(), call_type='And',
                                 inputs=[_branch(rail, self.ids.take()), tree])
                    tree = outer
            bits = {None: 0, '': 0, 'set': SET, 'reset': RESET, 'jump': JUMP, 'return': RETURN}.get(
                c.get('flags'), 0)
            if c.get('negated'):
                bits |= NEG
            items.append(_assign(c['var'], c.get('type') or 'BOOL', tree, id_=self.ids.take(),
                                 opid=self.ids.take(), bits=bits,
                                 comment=c.get('comment') or '', symbol=c.get('symbol_comment') or ''))
        return M.Obj(T_NETWORK, [
            ('ILActive', M.F_BOOL, None, False),
            ('FBDValid', M.F_BOOL, None, False),
            ('ILValid', M.F_BOOL, None, False),
            ('ILLines', M.F_HOM_LIST_TI, None, _coll([])),
            ('Comment', M.F_STRING, None, comment),
            ('Title', M.F_STRING, None, title),
            ('Label', M.F_STRING, None, label),
            ('OutCommented', M.F_BOOL, None, bool(spec.get('out_commented'))),
            ('NetworkItems', M.F_HOM_LIST_TI, None, _coll(items)),
            ('Connectors', M.F_HOM_LIST_TI, None, _coll([])),
            ('Id', M.F_UINT, None, self.ids.take()),
        ])


def _kept_top(v):
    """The largest `Id` inside objects carried by rungs (anything that is already an archive object)."""
    if isinstance(v, M.Obj):
        return last_id(v)
    if isinstance(v, dict):
        return max((_kept_top(x) for x in v.values()), default=0)
    if isinstance(v, (list, tuple)):
        return max((_kept_top(x) for x in v), default=0)
    return 0


def build(networks, start_id=1, start_branch=1, comment=''):
    """Rungs -> an LD body object.  -> (object, next id, next branch number).

    Objects kept from a read (EN / ENO of a box, `('raw', object)`) keep their ids: new ids start above them, so
    nothing in the body gets a number twice and the returned counter covers them.
    """
    ids = Ids(max(int(start_id), _kept_top(networks) + 1))
    net = _Net(ids, int(start_branch))
    built = [net.network(spec) for spec in networks]
    body = M.Obj(T_LD, [
        ('NetworkListComment', M.F_STRING, None, comment or ''),
        ('DefaultViewMode', M.F_STRING, None, 'Ld'),
        ('NetworkList', M.F_HET_LIST_TI, None, _coll(built, M.F_HET_LIST_TI)),
        ('BranchCounter', M.F_INT, None, net.branch),
        ('ValidIds', M.F_BOOL, None, True),
    ])
    return body, ids.n, net.branch


def stub(comment=''):
    """An empty ladder body (a POU that is drawn but has no rung yet)."""
    return build([], comment=comment)[0]


def last_id(body):
    """The largest `Id` inside a body — what the POU's id counter must be at least."""
    top = 0

    def walk(v):
        nonlocal top
        if isinstance(v, M.Obj):
            if v.is_null:
                return
            for k, x in zip(v.names, v.values):
                if k == 'Id' and isinstance(x, int):
                    top = max(top, x)
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)
        elif isinstance(v, M.Dict):
            for _, x in v.items:
                walk(x)

    walk(body)
    return top


def last_branch(body):
    top = 0

    def walk(v):
        nonlocal top
        if isinstance(v, M.Obj):
            if v.is_null:
                return
            if v.type_guid == T_BRANCH:
                top = max(top, v.get('VarId') or 0)
            for x in v.values:
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)

    walk(body)
    return top


# ---- objects to rungs ------------------------------------------------------------------------------------
def _operand_text(o):
    if not isinstance(o, M.Obj) or o.is_null:
        return ''
    return (o.get('Operand') or '').strip()


def _bits(o):
    if not isinstance(o, M.Obj) or o.is_null:
        return 0
    fl = o.get('Flags')
    if not isinstance(fl, M.Obj) or fl.is_null:
        return 0
    return int(fl.get('Flags') or 0)


def _kept(v):
    return None if v is None or (isinstance(v, M.Obj) and v.is_null) else v


def _tree(v, branches=None):
    """One node of a body -> the IR tree (unknown nodes come back as ('raw', object))."""
    if v is None or (isinstance(v, M.Obj) and v.is_null):
        return None
    if not isinstance(v, M.Obj):
        return ('raw', v)
    if v.type_guid == T_CONTACT:
        op = v.get('Operand')
        name, bits = _operand_text(op), _bits(op)
        if not name:
            return None
        nu = name.upper()
        if nu in ('TRUE', 'FALSE'):
            return ('const', (nu == 'TRUE') != bool(bits & NEG))
        if bits & (RISING | FALLING):
            # the negation bit stays with the edge: `NEG | RISING` is a negated P contact, not a plain one
            return ('edge', name, bits & (RISING | FALLING | NEG))
        typ = op.get('Type')
        if typ and typ.upper() != 'BOOL' and bits == 0:
            return ('value', name, typ)
        return ('not', name) if bits & NEG else ('var', name)
    if v.type_guid == T_TERMINATOR:          # an unconnected pin (Input null) — not a tree node
        inner = v.get('Input')
        if inner is None or (isinstance(inner, M.Obj) and inner.is_null):
            return None
        return _tree(inner, branches)
    if v.type_guid == T_BRANCH:
        if v.get('Input') is None or (isinstance(v.get('Input'), M.Obj) and v['Input'].is_null):
            return ('rail', v.get('VarId'))
        return _tree(v['Input'], branches)
    if v.type_guid == T_BOX:
        kind = (v.get('BoxType') or '').upper()
        inputs = [x for x in v['InputItems']] if isinstance(v.get('InputItems'), M.Coll) else []
        if kind in ('AND', 'OR'):
            items = [t for t in (_tree(x, branches) for x in inputs)
                     if t is not None and not (isinstance(t, tuple) and t[0] == 'rail')]
            if len(items) == 1:
                return items[0]
            return ('and' if kind == 'AND' else 'or', items)
        pins = v.get('InputParam')
        names = list(pins['Names']) if isinstance(pins, M.Obj) and not pins.is_null else []
        types = list(pins['Types']) if isinstance(pins, M.Obj) and not pins.is_null else []
        inst = v.get('Instance')
        outs = v.get('OutputItems')
        outputs, output_types = [], []
        if isinstance(outs, M.Obj) and not outs.is_null and isinstance(outs.get('OutputItems'), M.Coll):
            # an unconnected output keeps its slot: the outputs after it stay on their own pins
            outputs = [_operand_text(x) for x in outs['OutputItems']]
            output_types = [(x.get('Type') or '') if isinstance(x, M.Obj) and not x.is_null else ''
                            for x in outs['OutputItems']]
        opins = v.get('OutputParam')
        out_names = list(opins['Names']) if isinstance(opins, M.Obj) and not opins.is_null else []
        out_ptypes = list(opins['Types']) if isinstance(opins, M.Obj) and not opins.is_null else []
        call = v.get('CallType')
        call = call.value if isinstance(call, M.Prim) else (call or '')
        return ('box', {'type': v.get('BoxType') or '', 'call': str(call),
                        'instance': _operand_text(inst) or None,
                        'instance_type': (inst.get('Type') or '') if isinstance(inst, M.Obj) and not inst.is_null else '',
                        'inputs': [_tree(x, branches) for x in inputs],
                        'pins': names, 'pin_types': types, 'outputs': outputs, 'output_types': output_types,
                        'out_pins': out_names, 'out_pin_types': out_ptypes, 'bits': _bits(v),
                        # EN / ENO are kept as drawn: the box stays enabled by the same condition
                        'en': _kept(v.get('EN')), 'eno': _kept(v.get('ENO'))})
    return ('raw', v)


def read(body):
    """An LD body -> rungs: [{'id', 'comment', 'title', 'label', 'out_commented', 'coils': [...]}].

    A coil is `{'var', 'type', 'flags': None|'set'|'reset', 'negated', 'expr', 'comment', 'symbol_comment'}`.
    Elements the writer does not model come back as `('raw', object)` inside `expr`, so a body read and written
    again keeps them.
    """
    out = []
    nets = body.get('NetworkList') if isinstance(body, M.Obj) else None
    for net in (nets if isinstance(nets, M.Coll) else []):
        coils = []
        items = list(net['NetworkItems']) if isinstance(net.get('NetworkItems'), M.Coll) else []
        for it in items:
            if not isinstance(it, M.Obj) or it.is_null or it.type_guid != T_ASSIGN:
                continue
            outs = it.get('OutputItems')
            ops = []
            if isinstance(outs, M.Obj) and not outs.is_null and isinstance(outs.get('OutputItems'), M.Coll):
                ops = [x for x in outs['OutputItems'] if isinstance(x, M.Obj) and not x.is_null]
            bits = _bits(it)
            # Flags.cs: 1 negation, 2 set, 3 reset (set + the negation bit), 4 jump, 8 return, 16/32 edge
            if bits & SET:
                flags = 'reset' if bits & NEG else 'set'
            else:
                flags = {JUMP: 'jump', RETURN: 'return'}.get(bits & (JUMP | RETURN))
            expr = _tree(it.get('RValue'))
            if isinstance(expr, tuple) and expr and expr[0] == 'rail':
                expr = None
            for op in ops:
                coils.append({'var': _operand_text(op), 'type': op.get('Type') or 'BOOL', 'flags': flags,
                              'negated': bool(bits & NEG) and not flags, 'expr': expr,
                              'comment': op.get('Comment') or '', 'symbol_comment': op.get('SymbolComment') or ''})
        row = {'id': net.get('Id'), 'comment': net.get('Comment') or '', 'title': net.get('Title') or '',
                    'label': net.get('Label') or '', 'out_commented': bool(net.get('OutCommented')),
                    'coils': coils}
        if len(items) == 1 and isinstance(items[0], M.Obj) and items[0].type_guid == T_BOX:
            row['call'] = _tree(items[0])
        out.append(row)
    return out


def names(body):
    """Every operand text a body uses, in order, once — for the cross-check before a compile."""
    seen = {}

    def walk(v):
        if isinstance(v, M.Obj):
            if v.is_null:
                return
            if v.type_guid in (T_OPERAND, T_CONTACT):
                op = v if v.type_guid == T_OPERAND else v.get('Operand')
                t = _operand_text(op)
                if t and t.upper() not in ('TRUE', 'FALSE'):
                    seen.setdefault(t)
                if isinstance(op, M.Obj) and not op.is_null:
                    ty = op.get('Type') or ''
                    if ty:
                        seen.setdefault(f'{t}:{ty}') if False else None
            for x in v.values:
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)

    walk(body)
    return list(seen)
