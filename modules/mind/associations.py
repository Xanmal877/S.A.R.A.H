"""Evidence paths for attention and reflection, independent of the voice and translator."""
from collections import defaultdict, deque
from dataclasses import dataclass
import re

from modules.memory import local_mark, recall
from modules.mind import relations

HOPS, FANOUT, VISITS, ROOTS = 5, 8, 64, 8


@dataclass(frozen=True)
class Finding:
    rule: str
    text: str
    evidence: tuple
    confidence: float
    episode: dict = None

    @property
    def refs(self):
        return tuple(link.ref for link in self.evidence)

    def mark(self):
        if any(e.local for e in self.evidence) or (self.episode or {}).get(local_mark.FIELD):
            local_mark.turn_on()


def _finding(rule, text, path, episode=None):
    evidence = tuple(e for _, group in path for e in group)
    # Another kind of evidence can support a link; it cannot remove the weakest premise.
    strengths = [min(0.99, best.weight + 0.15 * (sum(e.weight for e in group) - best.weight))
                 for best, group in path]
    confidence = min(strengths) * 0.9 ** (len(path) - 1)
    if episode:
        confidence = min(confidence, episode['confidence'] * relations.DATA['reliability'][episode['source_kind']])
    if rule != 'association':
        report = any(best.source == 'user_stated' for best, _ in path)
        prefix = 'If what you told me holds, ' if report else 'I infer that '
        if confidence < 0.25:
            prefix = 'I am unsure, but ' + ('if that report holds, ' if report else '')
        text = prefix + text + '.'
    return Finding(rule, text, evidence, round(confidence, 4), episode)


def _conclusion(character, root, end, steps, path):
    if len(steps) < 2 or all(e.source == 'general' for e, _ in path):
        return None
    if steps[-1] == '<has' and end == character and 'worn_on' in steps:
        site = steps.index('worn_on')
        if (all(s == 'is_a' for s in steps[:site]) and steps[site+1] == '<on'
                and all(s == '<is_a' for s in steps[site+2:-1])):
            part = path[-1][0].right
            place = next(e.right for e, _ in path if e.verb == 'worn_on')
            return _finding('fit', f'a {root} may need room for my {part} at the {place}', path)
    if all(s == 'in' for s in steps):
        return _finding('containment', f'{root} is inside {end}', path)
    if all(s == 'causes' for s in steps):
        return _finding('possible cause', f'{root} could contribute to {end}', path)
    if all(s == 'is_a' for s in steps[:-1]) and steps[-1] in ('is_a', 'worn_on', 'on', 'material', 'color'):
        phrase = relations.DATA['phrasing'][steps[-1]]
        return _finding('inheritance', f'{root} typically {phrase} {end}', path)
    return None


def _graph(usable):
    graph = defaultdict(list)
    for edge, group in usable:
        graph[edge.left].append((edge.right, edge.verb, edge, group))
        graph[edge.right].append((edge.left, '<' + edge.verb, edge, group))
    for node, links in graph.items():
        links.sort(key=lambda item: (item[2].weight, item[2].salience, item[2].at), reverse=True)
        graph[node] = links[:FANOUT]
    return graph


def _walk(graph, roots):
    queue = deque(((root,), (), ()) for root in roots[:ROOTS])
    for _ in range(VISITS):
        if not queue:
            return
        nodes, steps, path = queue.popleft()
        if path:
            yield nodes[0], nodes[-1], steps, path
        if len(path) == HOPS:
            continue
        for end, verb, edge, group in graph.get(nodes[-1], ()):
            if end in nodes or edge.weight <= 0:
                continue
            if verb.startswith('<') and verb not in ('<related', '<has') and 'worn_on' not in steps:
                continue
            if '<has' in steps or ('<on' in steps and verb not in ('<is_a', '<has')):
                continue
            queue.append(((*nodes, end), (*steps, verb), (*path, (edge, group))))


def _conflict(choices, path=()):
    sides = sorted(choices, key=lambda edge: edge.weight, reverse=True)[:2]
    a, b = sides
    return Finding('conflict', f'I am not sure about {a.left}: the evidence differs ({a.right} or {b.right}).',
                   tuple(e for _, group in path for e in group) + tuple(sides), 0.0)


def _episodes(episodes, graph, roots, exclude):
    by_name = defaultdict(list)
    for row in episodes:
        if row['id'] in exclude:
            continue
        names = relations.names(row['content']) & graph.keys()
        if not names.intersection(roots):
            for name in names:
                by_name[name].append(row)
    return by_name


def _score(finding, focus):
    rows = finding.evidence
    attention = any(e.left in focus or e.right in focus for e in rows)
    salience = max(e.salience for e in rows)
    if finding.episode:
        salience = finding.episode['salience']
    rank = {'conflict': 3, 'fit': 2, 'association': 0}.get(finding.rule, 1)
    recent = finding.episode['recorded_at'] if finding.episode else max(e.at for e in rows)
    return rank, finding.confidence + 0.15 * salience + 0.1 * attention, recent, finding.refs


def find(character, text, *, exclude=(), focus=(), idle=False, project=''):
    """One best reason and one related experience at most. The original words, not model tags, give roots."""
    query = text[:1000].casefold()
    if not idle and not set(recall.terms(query)) - relations.SKIP - {character}:
        return []
    fitting = idle or '?' not in query or re.search(r'\b(?:wear\w*|fit\w*|put on|accommodate|room)\b', query)
    if not fitting and not re.search(r'\b(?:where|inside|cause\w*|why|type|kind|made|color|remember|recall|about)\b', query):
        return []
    links, episodes = relations.landscape(character, project)
    usable, conflicts = relations.assess(links)
    graph = _graph(usable)
    if idle:
        seeds = [e.left for e in links if e.source != 'general']
        seeds.extend(e.left for e in links if e.verb == 'worn_on')
    else:
        names = relations.names(text) - {character, 'owner'}
        seeds = sorted(names & graph.keys(), key=lambda name: (-len(name), name))
    roots = list(dict.fromkeys(seeds))[:ROOTS]
    conclusions = [_conflict(group) for group in conflicts if idle or group[0].left in names]
    uncertain = {group[0].left: group for group in conflicts if group[0].verb == 'in'}
    if not roots:
        return conclusions[:1]
    memories = []
    by_name = {} if idle else _episodes(episodes, graph, roots, exclude)
    for root, end, steps, path in _walk(graph, roots):
        if not idle and end in uncertain and all(step == 'in' for step in steps):
            conclusions.append(_conflict(uncertain[end], path))
            continue
        if result := _conclusion(character, root, end, steps, path):
            if result.rule != 'fit' or fitting:
                conclusions.append(result)
        if len(path) > 3 or end in (character, 'owner') or any(s.startswith('<') and s != '<related' for s in steps):
            continue
        for row in by_name.get(end, ())[:FANOUT]:
            if any(edge.ref == f"e{row['id']}" for edge, _ in path):
                continue
            memories.append(_finding('association', end, path, row))
    if idle:
        return sorted(conclusions, key=lambda result: _score(result, focus), reverse=True)[:ROOTS]
    return [max(group, key=lambda result: _score(result, focus)) for group in (conclusions, memories) if group]
