import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

from pymorphy3 import MorphAnalyzer  # type: ignore[import-untyped]

from telegram_knowledge_base.domain.tagging import (
    TagAssignment,
    TaggingPost,
    TagOrigin,
    TagProfile,
    TagSuggestionCandidate,
)

_WORDS = re.compile(r"[^\W_]+", flags=re.UNICODE)
_URLS = re.compile(r"(?:https?://|www\.|t\.me/)\S+", flags=re.IGNORECASE)
_IGNORED_PHRASES = frozenset(
    {
        "самом деле",
        "каждый день",
        "шаббат шалом",
        "шаббат шалый",
        "регистрация тут",
        "речь идти",
        "речь пойти",
        "светлый память",
    }
)
_PREMIER_CONTEXT = frozenset({"министр", "правительство", "кабинет"})
_BEN_GVIR_FORMS = frozenset({"гвир", "гвира", "гвире", "гвиру", "гвиром"})
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "but",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "with",
        "channel",
        "read",
        "source",
        "subscribe",
        "telegram",
        "без",
        "был",
        "была",
        "будет",
        "были",
        "бы",
        "быть",
        "в",
        "во",
        "вы",
        "ваш",
        "ваша",
        "ваши",
        "весь",
        "вся",
        "все",
        "всего",
        "всё",
        "для",
        "до",
        "его",
        "ее",
        "ему",
        "ей",
        "ими",
        "им",
        "он",
        "она",
        "они",
        "если",
        "есть",
        "же",
        "за",
        "и",
        "или",
        "из",
        "как",
        "к",
        "ко",
        "когда",
        "который",
        "кто",
        "кого",
        "кому",
        "мы",
        "может",
        "можно",
        "на",
        "не",
        "но",
        "о",
        "об",
        "от",
        "по",
        "под",
        "пока",
        "после",
        "при",
        "просто",
        "про",
        "с",
        "со",
        "свой",
        "так",
        "также",
        "то",
        "того",
        "только",
        "теперь",
        "у",
        "уже",
        "ещё",
        "еще",
        "самом",
        "сам",
        "деле",
        "каждый",
        "каждую",
        "каждое",
        "каждые",
        "тут",
        "шалом",
        "их",
        "чтобы",
        "снова",
        "здесь",
        "там",
        "тогда",
        "тот",
        "этот",
        "какой",
        "сегодня",
        "вчера",
        "завтра",
        "сейчас",
        "очень",
        "почти",
        "даже",
        "больше",
        "меньше",
        "около",
        "тысяча",
        "год",
        "года",
        "году",
        "лет",
        "дело",
        "речь",
        "идти",
        "идёт",
        "память",
        "тысяч",
        "что",
        "это",
        "я",
        "источник",
        "канал",
        "подписаться",
        "подписывайтесь",
        "ссылка",
        "телеграм",
        "читать",
    }
)


class LocalTaggingEngine:
    version = "local-statistical-9"

    def suggest_tags(
        self,
        posts: list[TaggingPost],
        profiles: list[TagProfile],
        excluded_keys: frozenset[str] = frozenset(),
    ) -> list[TagSuggestionCandidate]:
        posts = [post for post in posts if _has_meaningful_text(post.text)]
        if not posts:
            return []
        known = {
            " ".join(_tokens(value))
            for profile in profiles
            for value in (profile.name, *profile.aliases, *profile.phrases)
            if value.strip()
        }
        boilerplate = _repeated_boundary_terms(posts)
        counts: Counter[str] = Counter()
        documents: dict[str, set[tuple[str, int]]] = defaultdict(set)
        posts_by_id = {(post.source_id, post.message_id): post for post in posts}
        for post in posts:
            tokens = _tokens(post.text)
            phrases = [
                f"{left} {right}"
                for left, right in zip(tokens, tokens[1:], strict=False)
            ]
            phrases.extend(
                f"{left} {middle} {right}"
                for left, middle, right in zip(
                    tokens,
                    tokens[1:],
                    tokens[2:],
                    strict=False,
                )
            )
            for phrase in phrases:
                counts[phrase] += 1
                documents[phrase].add((post.source_id, post.message_id))
        minimum_documents = 2 if len(posts) > 1 else 1
        candidates: list[TagSuggestionCandidate] = []
        for phrase, occurrences in counts.items():
            evidence = tuple(
                sorted(documents[phrase], key=lambda item: (item[0], item[1]))
            )
            if (
                phrase in known
                or phrase in excluded_keys
                or phrase in _IGNORED_PHRASES
                or len(evidence) < minimum_documents
                or any(token in boilerplate for token in phrase.split())
            ):
                continue
            token_count = len(phrase.split())
            if not _is_discriminative(
                document_count=len(evidence),
                post_count=len(posts),
                token_count=token_count,
            ):
                continue
            score = len(evidence) / len(posts)
            evidence_spans = tuple(
                (source_id, message_id, start, end)
                for source_id, message_id in evidence
                for start, end in _matching_spans(
                    posts_by_id[(source_id, message_id)].text, phrase
                )
            )
            candidates.append(
                TagSuggestionCandidate(
                    phrase.capitalize(),
                    phrase,
                    score,
                    occurrences,
                    evidence,
                    evidence_spans,
                )
            )
        candidates.sort(key=lambda item: (-item.score, -item.occurrences, item.key))
        return candidates[:100]

    def assign_tags(
        self, posts: list[TaggingPost], profiles: list[TagProfile]
    ) -> list[TagAssignment]:
        assignments: list[TagAssignment] = []
        prepared = [
            (
                profile,
                tuple(
                    " ".join(_tokens(phrase))
                    for phrase in (*profile.aliases, *profile.phrases)
                ),
                tuple(_token_set(example) for example in profile.examples),
            )
            for profile in profiles
        ]
        for post in (post for post in posts if _has_meaningful_text(post.text)):
            text = " ".join(_tokens(post.text))
            post_tokens = _token_set(post.text)
            if not post_tokens:
                continue
            for profile, aliases, examples in prepared:
                phrase_scores = [
                    0.95 for phrase in aliases if phrase and phrase in text
                ]
                similarity_scores = [
                    len(post_tokens & example) / len(post_tokens | example)
                    for example in examples
                    if example
                ]
                if phrase_scores:
                    confidence = max(phrase_scores)
                elif similarity_scores:
                    confidence = min(0.9, max(similarity_scores) * 0.85)
                else:
                    continue
                if confidence > 0:
                    assignments.append(
                        TagAssignment(
                            post.source_id,
                            post.message_id,
                            profile.tag_id,
                            TagOrigin.CONTEXT,
                            round(confidence, 6),
                        )
                    )
        return assignments


def _tokens(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", _URLS.sub(" ", text)).casefold()
    raw_tokens = _WORDS.findall(normalized)
    lemmas = [_lemma(token) for token in raw_tokens]
    for index, token in enumerate(raw_tokens):
        if token != "премьера":
            if (
                token in _BEN_GVIR_FORMS
                and index > 0
                and raw_tokens[index - 1] == "бен"
            ):
                lemmas[index] = "гвир"
            continue
        neighbors = [
            lemmas[index - 1] if index > 0 else "",
            lemmas[index + 1] if index + 1 < len(lemmas) else "",
        ]
        if _PREMIER_CONTEXT.intersection(neighbors):
            lemmas[index] = "премьер"
    return tuple(lemma for lemma in lemmas if lemma)


def _matching_spans(text: str, phrase: str) -> tuple[tuple[int, int], ...]:
    url_spans = [match.span() for match in _URLS.finditer(text)]
    raw_matches = [
        match
        for match in _WORDS.finditer(text)
        if not any(
            start < match.end() and end > match.start() for start, end in url_spans
        )
    ]
    raw_tokens = [
        unicodedata.normalize("NFKC", match.group()).casefold() for match in raw_matches
    ]
    lemmas = [_lemma(token) for token in raw_tokens]
    for index, token in enumerate(raw_tokens):
        if token != "премьера":
            if (
                token in _BEN_GVIR_FORMS
                and index > 0
                and raw_tokens[index - 1] == "бен"
            ):
                lemmas[index] = "гвир"
            continue
        neighbors = [
            lemmas[index - 1] if index > 0 else "",
            lemmas[index + 1] if index + 1 < len(lemmas) else "",
        ]
        if _PREMIER_CONTEXT.intersection(neighbors):
            lemmas[index] = "премьер"
    matched_tokens = [lemma for lemma in _tokens(phrase) if lemma]
    if not matched_tokens:
        return ()
    if len(matched_tokens) == 1:
        return tuple(
            match.span()
            for match, lemma in zip(raw_matches, lemmas, strict=True)
            if lemma == matched_tokens[0]
        )
    result: list[tuple[int, int]] = []
    for start_index, lemma in enumerate(lemmas):
        if lemma != matched_tokens[0]:
            continue
        matched_index = 1
        end_index = start_index
        for candidate_index in range(start_index + 1, len(lemmas)):
            candidate_lemma = lemmas[candidate_index]
            if not candidate_lemma:
                continue
            if candidate_lemma != matched_tokens[matched_index]:
                break
            matched_index += 1
            end_index = candidate_index
            if matched_index == len(matched_tokens):
                result.append(
                    (
                        raw_matches[start_index].start(),
                        raw_matches[end_index].end(),
                    )
                )
                break
    return tuple(result)


def _token_set(text: str) -> frozenset[str]:
    return frozenset(_tokens(text))


_MORPH = MorphAnalyzer()


@lru_cache(maxsize=100_000)
def _lemma(token: str) -> str:
    if len(token) < 3 or token.isdigit():
        return ""
    if token in _STOPWORDS:
        return ""
    if token.isascii():
        return token
    parsed = _MORPH.parse(token)
    normalized = str(parsed[0].normal_form) if parsed else token
    return "" if normalized in _STOPWORDS else normalized


def _has_meaningful_text(text: str) -> bool:
    tokens = _tokens(text)
    if len(tokens) >= 4:
        return True
    return not _URLS.search(text) and bool(tokens)


def _repeated_boundary_terms(posts: list[TaggingPost]) -> frozenset[str]:
    if len(posts) < 2:
        return frozenset()
    boundaries: dict[str, set[tuple[str, int]]] = defaultdict(set)
    for post in posts:
        lines = [line.strip() for line in post.text.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        boundary_lines = {*lines[:1], *lines[-2:]}
        for line in boundary_lines:
            phrase = " ".join(_tokens(line))
            if phrase:
                boundaries[phrase].add((post.source_id, post.message_id))
    minimum_documents = max(2, (len(posts) + 3) // 4)
    repeated_terms: set[str] = set()
    for phrase, documents in boundaries.items():
        if len(documents) >= minimum_documents:
            repeated_terms.update(phrase.split())
    return frozenset(repeated_terms)


def _is_discriminative(
    *, document_count: int, post_count: int, token_count: int
) -> bool:
    coverage = document_count / post_count
    if post_count >= 100:
        maximum = 0.15 if token_count == 1 else 0.3
    elif post_count >= 20:
        maximum = 0.35 if token_count == 1 else 0.65
    else:
        maximum = 1.0
    return coverage <= maximum
