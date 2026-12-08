"""Style cards: what a reference project of the company is built of, without the project itself.

A card is `catalog/styles/<номер>.json`. It comes to every PC with plc-kit, so «does this style have a block of its
own for a noria?» is answered where the library of reference texts (plc_refs_build) was never built. The cards are
made elsewhere, from the projects; here they are only read.

What is read — the fields the maker of the cards must keep (the rest of a card is carried along untouched):

    id           the number of the style, the same as the name of the file: «621-01-ST»
    language     ST or LD: the language most of the project is written in
    controller   the model of the controller
    blocks       [{name, kind, kind_source}] — the function blocks of the project
                 kind         the kind of mechanism the block is for, in the words of plcrefs.TAGS (noria, conveyor,
                              gate…); '' — «вид не определён»
                 kind_source  where the kind comes from: `name` — guessed from the name of the block, a proposal the
                              engineer corrects; anything else — said by a person. Required when kind is not empty

A card holds no addresses, no instance names, no group names, no name of the object and no program text.
"""
import json
import os

import plcrefs
import plcstage

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'catalog', 'styles')
MAX_BYTES = 1_000_000
GUESSED = 'name'          # kind_source of a kind taken from the name of the block


class CardError(Exception):
    pass


def folder(path: str = '') -> str:
    """Where the cards lie: the folder of the argument, SYSAI_STYLE_CARDS (tests), else catalog/styles of plc-kit."""
    return path or os.environ.get('SYSAI_STYLE_CARDS') or DIR


def ids(path: str = '') -> list:
    """The numbers of the cards. No folder — no cards: plc-kit may come without them."""
    try:
        names = sorted(os.listdir(folder(path)))
    except OSError:
        return []
    return [n[:-5] for n in names if n.endswith('.json') and plcstage.STYLE_ID.fullmatch(n[:-5])]


def find(card_id: str, path: str = '') -> str:
    """The number of a card as its file is named, '' when there is none: «621-01-st» finds «621-01-ST»."""
    want = str(card_id or '').strip().lower()
    return next((i for i in ids(path) if i.lower() == want), '') if want else ''


def _block(row, where: str) -> dict:
    if not isinstance(row, dict) or not str(row.get('name') or '').strip():
        raise CardError(f'в карточке стиля {where} блок без имени (blocks[].name)')
    name = str(row['name']).strip()
    kind = str(row.get('kind') or '').strip().lower()
    source = str(row.get('kind_source') or '').strip()
    if kind and not source:
        raise CardError(f'в карточке стиля {where} у блока {name} назван вид «{kind}», но не сказано, откуда он '
                        f'(blocks[].kind_source: «{GUESSED}» — по имени блока)')
    return {**row, 'name': name, 'kind': kind, 'kind_source': source if kind else ''}


def load(card_id: str, path: str = '') -> dict:
    """The card of a style. A card that is not there, does not read or lacks what is read here is an error with the
    name of the file: a card taken for «no block of its own» would let the general block through without a word."""
    found = find(card_id, path)
    if not found:
        raise CardError(f'карточки стиля «{card_id}» нет (есть: {", ".join(ids(path)) or "ни одной"})')
    f = os.path.join(folder(path), found + '.json')
    try:
        if os.path.getsize(f) > MAX_BYTES:
            raise CardError(f'карточка стиля {f} больше 1 МБ: это не она')
        with open(f, encoding='utf-8-sig') as fh:
            data = json.load(fh)
    except OSError as exc:
        raise CardError(f'карточка стиля {f} не читается: {exc}') from None
    except ValueError:
        raise CardError(f'карточка стиля {f} повреждена: это не JSON') from None
    if not isinstance(data, dict) or str(data.get('id') or '').strip().lower() != found.lower():
        raise CardError(f'{f} — не карточка стиля «{found}»: поле id должно совпадать с именем файла')
    if not isinstance(data.get('blocks'), list):
        raise CardError(f'в карточке стиля {f} нет списка блоков (blocks)')
    return {**data, 'id': found, 'language': str(data.get('language') or '').strip().upper(),
            'controller': str(data.get('controller') or '').strip(), 'blocks': [_block(b, f) for b in data['blocks']]}


def kinds_of(kind: str, title: str = '') -> list:
    """The words a kind of mechanism of a specification is looked for under in a card: its own key first (a
    specification may name the kind exactly as the card does), then the tags its key and title carry — the vocabulary
    the cards are marked with (plcrefs.TAGS) without the tags that are no mechanism."""
    own = str(kind or '').strip().lower()
    tags = [t for t in plcrefs.tags_of(kind, title) if t not in plcrefs.NOT_A_MECHANISM]
    return [k for k in dict.fromkeys([own] + tags) if k]


def blocks_for(card: dict, kind: str, title: str = '') -> list:
    """The blocks the style has for this kind of mechanism: [{name, kind, kind_source, …}], [] — none. A block marked
    with the key of the kind itself wins over the blocks found by tags: tags are a guess, the key is not."""
    own = str(kind or '').strip().lower()
    exact = [b for b in card['blocks'] if own and b['kind'] == own]
    if exact:
        return exact
    tags = set(kinds_of(kind, title)) - {own}
    return [b for b in card['blocks'] if b['kind'] in tags]


def undetermined(card: dict) -> list:
    """The blocks of the card no kind of mechanism is known for («вид не определён»)."""
    return [b['name'] for b in card['blocks'] if not b['kind']]


def markdown(card: dict) -> str:
    """The card as a page: the blocks by kind of mechanism and where each kind comes from."""
    head = ' · '.join(x for x in (f"язык {card['language']}" if card['language'] else '',
                                  f"контроллер {card['controller']}" if card['controller'] else '') if x)
    out = [f"# Карточка стиля {card['id']}", '']
    if head:
        out += [head[:1].upper() + head[1:] + '.', '']
    known = [b for b in card['blocks'] if b['kind']]
    out += ['## Блоки по видам механизмов', '']
    if known:
        out += ['| Вид механизма | Блок | Откуда вид |', '|---|---|---|']
        for b in sorted(known, key=lambda b: (b['kind'], b['name'].lower())):
            said = 'по имени блока — предложение, правит инженер' if b['kind_source'] == GUESSED else b['kind_source']
            out.append(f"| {b['kind']} | `{b['name']}` | {said} |")
    else:
        out.append('Ни у одного блока вид механизма не определён.')
    rest = undetermined(card)
    if rest:
        out += ['', f"Вид не определён ({len(rest)}): " + ', '.join(f'`{n}`' for n in rest) + '.']
    out += ['', f"Механизм вида, для которого у стиля есть свой блок, пишется этим блоком, а не общим. Тексты образцов — "
                f"plc_refs_find {{style: \"{card['id']}\", mechanism: …}}, затем plc_refs_show с номером образца "
                f"(«{card['id']}.01»); для них нужна библиотека образцов (plc_refs_build)."]
    return '\n'.join(out) + '\n'
