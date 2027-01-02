"""A bounded view of living evidence. No extracted text or links survive their sources."""
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from modules.memory import local_mark, recall
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.sqlite_reader import read_rows
from modules.soul import pain
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID

DATA = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
WINDOW = 128
SKIP = frozenset(DATA['skip'].split())
_VERB = '|'.join(map(re.escape, sorted(DATA['verbs'], key=len, reverse=True)))
_NOUN = r"[a-z][\w-]{0,23}(?: [a-z][\w-]{0,23}){0,3}"
_CLAUSE = re.compile(rf'({_NOUN}?) ({_VERB}) ((?:the |an? )?{_NOUN})[.!]?')
_UNSAFE = re.compile(r'\b(?:if|or|but|and|not|never|no|probably|possibly|maybe|might|think|believe|'
                     r'said|says|guess|heard|told|claims?|suppose|seems?|perhaps|pretend|imagine|'
                     r'did|what|why|when|where|who|which|would|should|could|can|that|please|'
                     r'ignore|forget|remember|always|sometimes|usually|except|without|unless)\b')


@dataclass(frozen=True)
class Link:
    left: str
    verb: str
    right: str
    source: str
    ref: str
    weight: float
    salience: float = 0.0
    local: bool = False
    at: str = ''


def concept(text: str) -> str:
    name = re.sub(r'^(?:the|an?|my) ', '', text)
    return DATA['names'].get(name, name)


def general(text: str) -> str:
    """Exact subject and predicate, never a guess from a related word."""
    question = text.strip().casefold().rstrip('?.!')
    purpose = re.fullmatch(r'what (?:does (.+) do|is the (?:role|purpose|function) of (.+))', question)
    cause = re.fullmatch(r'(?:what causes|why is) (.+)', question)
    if purpose:
        noun = concept(purpose[1] or purpose[2])
        for subject, relation, value in DATA['defaults']:
            if relation == 'function' and subject == noun:
                return f'A {noun} {value}.'
    if cause:
        effect = concept(cause[1])
        if question.startswith('why is ') and ' ' in effect:
            noun, quality = effect.rsplit(' ', 1)
            effect = f'{quality} {noun}'
        for subject, relation, value in DATA['defaults']:
            if relation == 'causes' and value == effect:
                return f'One cause of {effect} is {subject}.'
    return ''


def names(text: str) -> set:
    words = re.findall(r'[\w-]+', text[:1000].casefold())[:64]
    return {concept(' '.join(words[i:i+n])) for i in range(len(words)) for n in range(1, 5)
            if i + n <= len(words) and words[i+n-1] not in SKIP}


def clause(text: str, character: str, source: str):
    """Only affirmative, single clauses. Do not take a fragment of a quote or qualification."""
    if not isinstance(text, str) or len(text) > 160 or not (match := _CLAUSE.fullmatch(text.casefold().strip())):
        return None
    left, verb, right = match.groups()
    if _UNSAFE.search(left) or _UNSAFE.search(right):
        return None
    left, right = concept(left), concept(right)
    if source == 'user_stated':
        left = {'i': 'owner', 'you': character}.get(left, left)
    if left == right or len(left) < 2 or len(right) < 2 or left in SKIP or right in SKIP:
        return None
    return left, DATA['verbs'][verb], right


def _window(store, table, key, decode, project):
    # Limit the primary-key walk *before* testing eligibility, even with years of stale revisions.
    fields = ('value', 'topic', 'source_note') if table == 'facts' else ('content', 'source')
    sizes = ' AND '.join(f'coalesce(length(CAST({field} AS BLOB)), 0) <= 2048' for field in fields)
    rows = read_rows(store.storage_path,
                     f'SELECT * FROM {table} WHERE {key} IN (SELECT {key} FROM {table} '
                     f'WHERE character_id=? ORDER BY {key} DESC LIMIT ?) AND (person_id IS NULL OR person_id=?) '
                     f'AND {sizes} AND coalesce(length(CAST(metadata_json AS BLOB)), 0) <= 4096 ORDER BY {key} DESC',
                     [store.character_id, WINDOW, OWNER_PERSON_ID])
    for raw in rows:
        row = decode(raw)
        if not local_mark.hidden(row) and (not row.get('project') or row['project'] == project):
            yield row


def _evidence(row, source, ref, triple):
    weight = DATA['reliability'][source] * row['confidence']
    return Link(*triple, source, ref, weight, row['salience'], bool(row.get(local_mark.FIELD)),
                row.get('created_at') or row['recorded_at'])


def _events(character, project):
    store = get_episodic_store(character)
    for row in _window(store, 'episodes', 'id', store._row_to_episode, project):
        meta = row.get('metadata') or {}
        if not isinstance(meta, dict) or meta.get('pain') or meta.get('bad') or not row['content']:
            continue
        if len(row['content']) > recall.RECORD_LIMIT or pain.said(row['content']):
            continue
        if row['source_kind'] not in ('user_stated', 'tool_evidence'):
            continue
        yield row


def landscape(character: str, project: str = '') -> tuple:
    """Current premises and episodes that can be recalled. A historical utterance is not a premise."""
    links = [Link(*triple, 'general', f'g{i}', DATA['reliability']['general'])
             for i, triple in enumerate(DATA['defaults'])]
    episodes = list(_events(character, project))
    seen = {row['id']: row for row in episodes}
    for row in episodes:
        if (observed(row)
                and (triple := clause(row['content'], character, 'observation'))):
            links.append(_evidence(row, 'observation', f"e{row['id']}", triple))
    store = get_semantic_store(character)
    facts = list(_window(store, 'facts', 'fact_id', store._row_to_fact, project))
    pending = {(r['person_id'], r['topic'], r.get('project')) for r in facts if r['status'] == 'hypothesis'}
    for row in facts:
        source = row['source_kind']
        if row['status'] != 'active' or source not in ('user_stated', 'tool_evidence'):
            continue
        if (row['person_id'], row['topic'], row.get('project')) in pending:
            continue
        if not (triple := clause(row['value'], character, source)) or pain.said(row['value']):
            continue
        if row['source_episode_id'] is not None:
            event = seen.get(row['source_episode_id'])
            if not event or observed(event) or source != event['source_kind'] or row['value'] != event['content']:
                continue
            row[local_mark.FIELD] = row.get(local_mark.FIELD) or event.get(local_mark.FIELD)
        links.append(_evidence(row, source, f"f{row['fact_id']}", triple))
    return links, episodes


def observed(row):
    return row['source_kind'] == 'tool_evidence' and row['kind'] == 'observation' and row['source'] == 'runtime'


def assess(links: list) -> tuple:
    """One vote per evidence class, never per telling. Incompatible single values halt that path."""
    slots = defaultdict(dict)
    for link in links:
        key = (link.left, link.verb, '' if link.verb in DATA['single'] else link.right)
        by_source = slots[key].setdefault(link.right, {})
        if link.source not in by_source or link.weight > by_source[link.source].weight:
            by_source[link.source] = link
    usable, conflicts = [], []
    for choices in slots.values():
        if len(choices) > 1:
            conflicts.append(tuple(max(group.values(), key=lambda e: e.weight) for group in choices.values()))
            continue
        evidence = tuple(next(iter(choices.values())).values())
        best = max(evidence, key=lambda e: e.weight)
        if best.weight > 0:
            usable.append((best, evidence))
    return usable, conflicts
