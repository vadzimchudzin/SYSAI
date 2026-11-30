"""CFC bodies of a Machine Expert `.project`: read them into a flat net of elements and write them back.

The model is the one the program uses: `CFCObject.plugin.dll` 4.3.0.0 (CODESYS 3.5.19.40) from the Machine Expert
2.2 folder, decompiled, and checked against the three CFC blocks of the customer's projects ("Instances" in
«Достоево», `PRG_Motohours` in «Вульковский рассвет», `POU` in «Родина»).

    CFC body       32d3375e-…  Items, ParameterInitializationMethodGenerator, RoutingPathTable, AutoSizeCanvas,
                              CanvasWidth, CanvasHeight, EditorConfiguration, AreElementsSpaceOptimized
    item list      cd57ba20-…  InnerList — a flat list: elements and connections side by side
    box            f5becf35-…  Inputs, Outputs, Texts, Parameters, PreparedParameters, PageArea, Bounds,
                              ElementGroupId, EnEno, KindOfCall, ContainsExtensibleInputs, Forced,
                              IsFeedbackStart, OwningPageId, Id
    input element  d51129f5-…  Output (one pin), Text (the operand), PageArea, Bounds, …, Id
    output element 8d9e2b78-…  Input (one pin), Text, PageArea, Bounds, …, Id
    connection     5ae2e111-…  Bounds, ElementGroupId, SourcePinId, DestPinId, Id
    pin (in)       c994f6e0-…  IsExtensiblePin and the common pin fields
    pin (in)       1570565e-…  the common pin fields
    pin (out)      65582d84-…  Bounds, ElementGroupId, Negated, SetReset, SetResetRef, PretendsToBeConnected, Id
    text           72f2b13f-…  Bounds, ElementGroupId, Text, Modifiable, Id
    comment        3487d131-…  Text         label 0ed44292-…

Two things that look odd and are not:

* `Bounds` is a **string** (`'13, 0, 0, 0'`) — a .NET `Rectangle` through its TypeConverter, not four numbers. The
  position matters only for the drawing; the compile reads the connections, so a writer may put elements on a grid.
* a connection points at **pins**, not at elements: `SourcePinId`/`DestPinId` are ids of pin objects that live
  inside a box (`Inputs.InnerList`, `Outputs.InnerList`) or inside an element (`Output`, `Input`). The writer
  therefore numbers pins and elements together from one counter.

Unknown elements (pages, connection marks, routing paths) are kept as they are: `read` returns them as
`{'k': 'raw', 'obj': …}` and `build` puts them back unchanged.
"""
import mearchive as M

T_CFC = '32d3375e-c010-41e2-9e43-b2fbf4f2b374'
T_ITEMLIST = 'cd57ba20-558b-4b98-96c1-73c6000c3087'
T_BOX = 'f5becf35-b1f3-4274-b411-81d4b63a1516'
T_IN = 'd51129f5-df27-4886-99d1-c564d2e2c1f6'
T_OUT = '8d9e2b78-3efe-4fe4-8160-f3a7381ddd8f'
T_CONN = '5ae2e111-ecff-4a21-b647-2d4da63f8db7'
T_PIN_IN = 'c994f6e0-311a-4a1c-bc38-75fe34892406'
T_PIN_IN2 = '1570565e-4cd5-490e-9211-f9985790d5db'
T_PIN_OUT = '65582d84-cf18-4ca0-be59-bf5a3d00b8f8'
T_TEXT = '72f2b13f-5349-4a8a-bbe6-2bccf3f42179'
T_COMMENT = '3487d131-7fd4-48ac-9e99-9e275c3b8ff8'
T_LABEL = '0ed44292-0b2c-49ee-b8bf-907ddca2abd0'
T_ROUTING = '4b8bcc79-5980-4868-b49e-005a8148859b'
T_EDITOR_CONFIG = '4f1e43e3-0667-4421-ad70-d7adf37c167a'

C_KIND = '{77f43dfe-ca6a-4869-828f-7609d8ed6ea6}'      # CFCKindOfCall
C_ACCESS = '{88453c7d-d652-4a27-a1b0-a1953be49a5c}'    # CFCPinAccess
C_SETRESET = '{24449d48-c96a-49c4-b9d1-a4ea34aedce3}'  # CFCPinSetReset
C_SETRESETREF = '{233bc97c-69fe-4d29-b40e-a9a9b854044e}'

EMPTY_BOX = '0, 0, 0, 0'

BOX_FIELDS = ('Inputs', 'Outputs', 'Texts', 'Parameters', 'PreparedParameters', 'PageArea', 'Bounds',
              'ElementGroupId', 'EnEno', 'KindOfCall', 'ContainsExtensibleInputs', 'Forced', 'IsFeedbackStart',
              'OwningPageId', 'Id')
ELEM_FIELDS = ('PageArea', 'Bounds', 'ElementGroupId', 'OwningPageId', 'Id')
PIN_FIELDS = ('Bounds', 'ElementGroupId', 'Negated', 'SetReset', 'SetResetRef', 'PretendsToBeConnected', 'Id')


class CfcError(ValueError):
    pass


def _guid(v):
    return v if v else None


def _enum(value, ctype):
    return M.Prim(M.F_TYPECONVERTER, value, ctype)


def _list(items, fmt=M.F_HOM_LIST_TI):
    items = list(items)
    if fmt == M.F_HET_LIST_TI:
        return M.Coll(fmt, None, None, items)
    return M.Coll(fmt, None, (M.F_ARCHIVABLE, None) if items else (M.F_NULL, None), items)


def _group_field(group):
    """`ElementGroupId` as read: `None` — the element is in no group (the field is written null)."""
    if group is None:
        return ('ElementGroupId', M.F_NULL, None, None)
    fmt, ctype, value = group
    return ('ElementGroupId', fmt, ctype, value)


def _group_of(obj):
    """-> (fmt, ctype, value) of a read `ElementGroupId`, or None when it is null / absent."""
    if not isinstance(obj, M.Obj) or obj.is_null or 'ElementGroupId' not in obj.names:
        return None
    i = obj.names.index('ElementGroupId')
    fmt, ctype = obj.tags[i]
    value = obj.values[i]
    if fmt == M.F_NULL or value is None:
        return None
    return (fmt, ctype, value)


def _inner(items):
    """CFCItemList: an object that wraps one list (the program keeps every collection that way)."""
    return M.Obj(T_ITEMLIST, [('InnerList', M.F_HOM_LIST_TI, None, _list(items))])


def _pin(kind, *, id_, bounds=EMPTY_BOX, value='', access='None', negated=False, set_reset='None',
         set_reset_ref='None', connected=False, extensible=None, group=None):
    """`extensible` None — the pin class without the field; False/True — the class that carries `IsExtensiblePin`."""
    """A pin of a box or the single pin of an element."""
    if kind == 'out':
        return M.Obj(T_PIN_OUT, [
            ('Bounds', M.F_STRING, None, bounds),
            _group_field(group),
            ('Negated', M.F_BOOL, None, bool(negated)),
            ('SetReset', M.F_TYPECONVERTER, C_SETRESET, _enum(set_reset, C_SETRESET)),
            ('SetResetRef', M.F_TYPECONVERTER, C_SETRESETREF, _enum(set_reset_ref, C_SETRESETREF)),
            ('PretendsToBeConnected', M.F_BOOL, None, bool(connected)),
            ('Id', M.F_UINT, None, int(id_)),
        ])
    cls = T_PIN_IN2 if extensible is None else T_PIN_IN
    obj = M.Obj(cls, [
        ('Bounds', M.F_STRING, None, bounds),
        _group_field(group),
    ])
    if extensible is not None:
        obj.set('IsExtensiblePin', bool(extensible), M.F_BOOL)
    for name, fmt, value_ in (('ProcessValue', M.F_STRING, value),
                              ('Access', M.F_TYPECONVERTER, _enum(access, C_ACCESS)),
                              ('Negated', M.F_BOOL, bool(negated)),
                              ('SetReset', M.F_TYPECONVERTER, _enum(set_reset, C_SETRESET)),
                              ('SetResetRef', M.F_TYPECONVERTER, _enum(set_reset_ref, C_SETRESETREF)),
                              ('PretendsToBeConnected', M.F_BOOL, bool(connected)),
                              ('Id', M.F_UINT, int(id_))):
        obj.set(name, value_, fmt)
    return obj


def _text(value, *, id_, bounds=EMPTY_BOX, modifiable=True, group=None):
    return M.Obj(T_TEXT, [
        ('Bounds', M.F_STRING, None, bounds),
        _group_field(group),
        ('Text', M.F_STRING, None, value or ''),
        ('Modifiable', M.F_BOOL, None, bool(modifiable)),
        ('Id', M.F_UINT, None, int(id_)),
    ])


def _box(spec, ids, pin_of):
    """A box with its pins; `pin_of` collects (pin object, path) so connections can be rewired."""
    inputs = [_pin('in', id_=ids(), bounds=p.get('bounds', EMPTY_BOX), value=p.get('value', ''),
                   access=p.get('access', 'None'), negated=p.get('negated', False),
                   set_reset=p.get('set_reset', 'None'), set_reset_ref=p.get('set_reset_ref', 'None'),
                   connected=p.get('connected', False), extensible=p.get('extensible'),
                   group=p.get('group'))
              for p in spec.get('inputs', ())]
    outputs = [_pin('out', id_=ids(), bounds=p.get('bounds', EMPTY_BOX), negated=p.get('negated', False),
                    set_reset=p.get('set_reset', 'None'), set_reset_ref=p.get('set_reset_ref', 'None'),
                    connected=p.get('connected', False), group=p.get('group'))
               for p in spec.get('outputs', ())]
    meta = list(spec.get('text_meta') or ())
    texts = []
    for i, t in enumerate(spec.get('texts', ())):
        m = t if isinstance(t, dict) else (meta[i] if i < len(meta) else {})
        texts.append(_text(t if isinstance(t, str) else t.get('text', ''), id_=ids(),
                           bounds=m.get('bounds', EMPTY_BOX), modifiable=m.get('modifiable', True),
                           group=m.get('group')))
    obj = M.Obj(T_BOX, [
        ('Inputs', M.F_ARCHIVABLE, None, _inner(inputs)),
        ('Outputs', M.F_ARCHIVABLE, None, _inner(outputs)),
        ('Texts', M.F_ARCHIVABLE, None, _inner(texts)),
        ('Parameters', M.F_ARCHIVABLE, None, _inner([]) if _absent(spec.get('parameters')) else spec['parameters']),
        ('PreparedParameters', M.F_NULL if _absent(spec.get('prepared')) else M.F_ARCHIVABLE, None,
         None if _absent(spec.get('prepared')) else spec['prepared']),
        ('PageArea', M.F_INT, None, int(spec.get('page_area') or 0)),
        ('Bounds', M.F_STRING, None, spec.get('bounds') or EMPTY_BOX),
        _group_field(spec.get('group')),
        ('EnEno', M.F_BOOL, None, bool(spec.get('en_eno'))),
        ('KindOfCall', M.F_TYPECONVERTER, C_KIND, _enum(spec.get('kind') or 'FunctionBlock', C_KIND)),
        ('ContainsExtensibleInputs', M.F_BOOL, None, bool(spec.get('extensible'))),
        ('Forced', M.F_BOOL, None, bool(spec.get('forced'))),
        ('IsFeedbackStart', M.F_BOOL, None, bool(spec.get('feedback_start'))),
        ('OwningPageId', M.F_INT, None, _page(spec)),
        ('Id', M.F_UINT, None, int(spec.get('id') or ids())),
    ])
    pin_of['in'].extend(inputs)
    pin_of['out'].extend(outputs)
    return obj


def _page(spec):
    """`OwningPageId` of a read element (the page it is drawn on); -1 — on no page (a new element)."""
    page = spec.get('page')
    return -1 if page is None else int(page)


def _element(spec, ids, pin_of):
    """An operand on the left (`in`: the value comes in from a variable) or on the right (`out`: it writes one)."""
    pin = _pin('out' if spec['k'] == 'in' else 'in', id_=ids(), bounds=spec.get('pin_bounds', EMPTY_BOX),
               value=spec.get('pin_value', ''), access=spec.get('access', 'None'),
               negated=spec.get('negated', False), set_reset=spec.get('set_reset', 'None'),
               set_reset_ref=spec.get('set_reset_ref', 'None'), connected=spec.get('connected', False),
               extensible=spec.get('extensible'), group=spec.get('pin_group'))
    text = _text(spec.get('text') or '', id_=ids(), bounds=spec.get('text_bounds', EMPTY_BOX),
                 modifiable=spec.get('text_modifiable', True), group=spec.get('text_group'))
    first = ('Output', pin) if spec['k'] == 'in' else ('Input', pin)
    obj = M.Obj(T_IN if spec['k'] == 'in' else T_OUT, [
        (first[0], M.F_ARCHIVABLE, None, first[1]),
        ('Text', M.F_ARCHIVABLE, None, text),
        ('PageArea', M.F_INT, None, int(spec.get('page_area') or 0)),
        ('Bounds', M.F_STRING, None, spec.get('bounds') or EMPTY_BOX),
        _group_field(spec.get('group')),
        ('OwningPageId', M.F_INT, None, _page(spec)),
        ('Id', M.F_UINT, None, int(spec.get('id') or ids())),
    ])
    pin_of['out' if spec['k'] == 'in' else 'in'].append(pin)
    return obj


def build(net, start_id=1):
    """A net of elements -> a CFC body. -> (object, next id).

    `net` is `{'items': [...], 'conns': [...], 'canvas': (w, h), 'auto': True}`; an item is
    `{'k': 'box', 'type': …, 'inputs': [...], 'outputs': [...], 'texts': [...]}` or
    `{'k': 'in'|'out', 'text': 'M_RUN', 'bounds': '0, 0, 0, 0'}`. A connection is `[src, dst]` where each end is
    `(item index, 'in'|'out', pin index)`.
    """
    # ids kept from a read (elements, and everything inside raw objects) must not be given out again
    counter = [max(int(start_id), _top_id(net) + 1)]

    def ids():
        counter[0] += 1
        return counter[0] - 1

    pin_of = {'in': [], 'out': []}
    items, where = [], []
    for spec in net.get('items', ()):
        if spec['k'] == 'raw':
            items.append(spec['obj'])
            where.append(None)
            continue
        if spec['k'] in ('comment', 'label'):
            obj = spec.get('obj')
            if not isinstance(obj, M.Obj):
                raise CfcError(f"{'комментарий' if spec['k'] == 'comment' else 'метку'} заново не пишем — "
                               f"только сохраняем прочитанный")
            if 'Text' in obj.names and spec.get('text') is not None:
                obj['Text'] = spec['text']
            items.append(obj)
            where.append(None)
            continue
        if spec['k'] == 'box':
            items.append(_box(spec, ids, pin_of))
            where.append((len(pin_of['in']) - len(spec.get('inputs', ())),
                          len(pin_of['out']) - len(spec.get('outputs', ())),
                          len(spec.get('inputs', ())), len(spec.get('outputs', ()))))
        else:
            items.append(_element(spec, ids, pin_of))
            side = 'out' if spec['k'] == 'in' else 'in'
            where.append((len(pin_of[side]) - 1, len(pin_of[side]) - 1, 1, 1) if side == 'in'
                         else (None, None, None, None))
    # every pin has a new id: the connections of the net are given by the old ones, so they are translated
    path_to_new = {}
    for i, obj in enumerate(items):
        if not isinstance(obj, M.Obj):
            continue
        if obj.type_guid == T_BOX:
            for side, key in (('in', 'Inputs'), ('out', 'Outputs')):
                holder = obj.get(key)
                inner = holder.get('InnerList') if isinstance(holder, M.Obj) and not holder.is_null else None
                for j, pin in enumerate(inner if isinstance(inner, M.Coll) else []):
                    if isinstance(pin, M.Obj) and not pin.is_null:
                        path_to_new[(i, side, j)] = pin.get('Id')
        elif obj.type_guid == T_IN:
            path_to_new[(i, 'out', 0)] = obj['Output']['Id']
        elif obj.type_guid == T_OUT:
            path_to_new[(i, 'in', 0)] = obj['Input']['Id']
    old_pins = net.get('pins') or {}
    # a pin read from a body belongs to an element by its id, not by its place in the list: an element taken out
    # moves the others up, and a wire of the removed one must not land on its neighbour
    owners = net.get('pin_owner') or {}
    index_of = {spec.get('id'): i for i, spec in enumerate(net.get('items', ())) if spec.get('id') is not None}

    def resolve(end):
        """A connection end: a path `(item, 'in'|'out', pin)` of this net, or a pin id read from a body."""
        if isinstance(end, (tuple, list)):
            key = (int(end[0]), str(end[1]), int(end[2]))
            if key not in path_to_new:
                raise CfcError(f'у связи нет такого вывода: {key}')
            return path_to_new[key]
        if end in owners:
            item_id, side, j = owners[end]
            key = (index_of.get(item_id), side, j)
            if key in path_to_new:
                return path_to_new[key]
            raise CfcError(f'у связи нет такого вывода: {end} (элемент {item_id} убран)')
        if end in old_pins and old_pins[end] in path_to_new:
            return path_to_new[old_pins[end]]
        # a pin id of the body read that no element of the net keeps (its element was taken out): a wire to it
        # would point at nothing in Machine Expert
        raise CfcError(f'у связи нет такого вывода: {end}')

    conns = []
    for src, dst in net.get('conns') or ():
        a, b = resolve(src), resolve(dst)
        conns.append(M.Obj(T_CONN, [
            ('Bounds', M.F_STRING, None, '-1, 1, 0, 0'),
            ('ElementGroupId', M.F_NULL, None, None),
            ('SourcePinId', M.F_UINT, None, int(a)),
            ('DestPinId', M.F_UINT, None, int(b)),
            ('Id', M.F_UINT, None, ids()),
        ]))
    canvas = net.get('canvas') or (0, 0)
    body = M.Obj(T_CFC, [
        ('Items', M.F_ARCHIVABLE, None, _inner(items + conns)),
        ('ParameterInitializationMethodGenerator', M.F_NULL, None, None),
        ('RoutingPathTable', M.F_ARCHIVABLE, None, M.Obj(T_ROUTING, [
            # the routing of the wires is a cache the editor fills itself: a new block starts with none
            ('InnerDictionary', M.F_HH_DICT_TI, None,
             M.Dict(M.F_HH_DICT_TI, None, (M.F_ARCHIVABLE, None), (M.F_ARCHIVABLE, None), []))])),
        ('AutoSizeCanvas', M.F_BOOL, None, bool(net.get('auto', True))),
        ('CanvasWidth', M.F_INT, None, int(canvas[0] if len(canvas) > 0 else 0)),
        ('CanvasHeight', M.F_INT, None, int(canvas[1] if len(canvas) > 1 else 0)),
        ('EditorConfiguration', M.F_ARCHIVABLE, None,
         M.Obj(T_EDITOR_CONFIG, [('HideNamespaces', M.F_BOOL, None, False)])),
        ('AreElementsSpaceOptimized', M.F_BOOL, None, bool(net.get('optimized', False))),
    ])
    return body, counter[0]


def _absent(v):
    return v is None or (isinstance(v, M.Obj) and v.is_null)


def _top_id(net):
    """The largest id a net keeps from the body it was read from (its elements and its raw objects)."""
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
    for spec in net.get('items', ()):
        if isinstance(spec.get('id'), int):
            top = max(top, spec['id'])
        for key in ('obj', 'parameters', 'prepared'):
            walk(spec.get(key))
    return top


# ---- reading ---------------------------------------------------------------------------------------------
def _enum_value(v):
    return v.value if isinstance(v, M.Prim) else v


def _pin_ir(pin):
    if not isinstance(pin, M.Obj) or pin.is_null:
        return None
    out = {'bounds': pin.get('Bounds') or EMPTY_BOX, 'negated': bool(pin.get('Negated')),
           'set_reset': str(_enum_value(pin.get('SetReset')) or 'None'),
           'set_reset_ref': str(_enum_value(pin.get('SetResetRef')) or 'None'),
           'connected': bool(pin.get('PretendsToBeConnected')), 'group': _group_of(pin)}
    if 'ProcessValue' in pin.names:
        out['value'] = pin.get('ProcessValue') or ''
        out['access'] = str(_enum_value(pin.get('Access')) or 'None')
    if 'IsExtensiblePin' in pin.names:
        out['extensible'] = bool(pin.get('IsExtensiblePin'))
    return out


def _read_page(obj):
    page = obj.get('OwningPageId') if 'OwningPageId' in obj.names else None
    return None if page is None or int(page) == -1 else int(page)


def _texts(container):
    out = []
    if isinstance(container, M.Obj) and not container.is_null:
        inner = container.get('InnerList')
        for t in (inner if isinstance(inner, M.Coll) else []):
            if isinstance(t, M.Obj) and not t.is_null:
                out.append({'text': t.get('Text') or '', 'bounds': t.get('Bounds') or EMPTY_BOX,
                            'modifiable': bool(t.get('Modifiable')), 'group': _group_of(t)})
    return out


def read(body):
    """A CFC body -> the net of elements: items, connections (as pin ids), canvas."""
    items = body.get('Items')
    lst = items.get('InnerList') if isinstance(items, M.Obj) and not items.is_null else None
    pins, owner = {}, {}
    out = []
    conns = []
    for it in (lst if isinstance(lst, M.Coll) else []):
        if not isinstance(it, M.Obj) or it.is_null:
            continue
        if it.type_guid == T_CONN:
            conns.append([it.get('SourcePinId'), it.get('DestPinId')])
            continue
        if it.type_guid == T_BOX:
            spec = {'k': 'box', 'id': it.get('Id'), 'bounds': it.get('Bounds') or EMPTY_BOX,
                    'page_area': it.get('PageArea') or 0, 'kind': str(_enum_value(it.get('KindOfCall')) or 'FunctionBlock'),
                    'en_eno': bool(it.get('EnEno')), 'extensible': bool(it.get('ContainsExtensibleInputs')),
                    'forced': bool(it.get('Forced')), 'feedback_start': bool(it.get('IsFeedbackStart')),
                    'texts': [t['text'] for t in _texts(it.get('Texts'))],
                    'text_meta': [{'bounds': t['bounds'], 'modifiable': t['modifiable'], 'group': t['group']}
                                  for t in _texts(it.get('Texts'))],
                    'group': _group_of(it), 'page': _read_page(it),
                    'parameters': it.get('Parameters'), 'prepared': it.get('PreparedParameters'),
                    'inputs': [], 'outputs': []}
            for side, key in (('in', 'Inputs'), ('out', 'Outputs')):
                holder = it.get(key)
                inner = holder.get('InnerList') if isinstance(holder, M.Obj) and not holder.is_null else None
                for pin in (inner if isinstance(inner, M.Coll) else []):
                    p = _pin_ir(pin)
                    if p is None:
                        continue
                    p['id'] = pin.get('Id')
                    j = len(spec['inputs'] if side == 'in' else spec['outputs'])
                    pins[pin.get('Id')] = (len(out), side, j)
                    owner[pin.get('Id')] = (it.get('Id'), side, j)
                    spec['inputs' if side == 'in' else 'outputs'].append(p)
            spec['texts'] = [t for t in spec['texts']]
            out.append(spec)
            continue
        if it.type_guid in (T_IN, T_OUT):
            side = 'in' if it.type_guid == T_IN else 'out'
            text = _texts(M.Obj(T_ITEMLIST, [('InnerList', M.F_HOM_LIST_TI, None, _list([it.get('Text')]))]))
            text = text[0] if text else {'text': '', 'bounds': EMPTY_BOX, 'modifiable': True}
            spec = {'k': side, 'id': it.get('Id'), 'bounds': it.get('Bounds') or EMPTY_BOX,
                    'page_area': it.get('PageArea') or 0, 'text': text['text'],
                    'text_bounds': text['bounds'], 'text_modifiable': text['modifiable'],
                    'text_group': text.get('group'), 'group': _group_of(it), 'page': _read_page(it)}
            pin = it.get('Output') if side == 'in' else it.get('Input')
            p = _pin_ir(pin) or {}
            # the pin's own rectangle and value are not the element's: they are kept apart
            spec.update({k: v for k, v in p.items() if k not in ('value', 'bounds', 'group')})
            spec['pin_group'] = p.get('group')
            if p:
                spec['pin_bounds'] = p['bounds']
            if 'value' in p:
                spec['pin_value'] = p['value']
            if pin is not None and not pin.is_null:
                pins[pin.get('Id')] = (len(out), 'out' if side == 'in' else 'in', 0)
                owner[pin.get('Id')] = (it.get('Id'), 'out' if side == 'in' else 'in', 0)
            out.append(spec)
            continue
        if it.type_guid in (T_COMMENT, T_LABEL):
            out.append({'k': 'comment' if it.type_guid == T_COMMENT else 'label', 'id': it.get('Id'),
                        'bounds': it.get('Bounds') or EMPTY_BOX, 'text': it.get('Text') or '', 'obj': it})
            continue
        out.append({'k': 'raw', 'obj': it})
    return {'items': out, 'conns': conns, 'pins': pins, 'pin_owner': owner,
            'canvas': (body.get('CanvasWidth') or 0, body.get('CanvasHeight') or 0),
            'auto': bool(body.get('AutoSizeCanvas')),
            'optimized': bool(body.get('AreElementsSpaceOptimized'))}


def names(body):
    """Every operand text a CFC block uses, in order, once."""
    seen = {}
    for item in read(body)['items']:
        if item['k'] in ('in', 'out') and item.get('text'):
            seen.setdefault(item['text'].strip())
        for t in item.get('texts') or ():
            if t and not t.startswith('%'):
                seen.setdefault(str(t).strip())
    return [t for t in seen if t]
