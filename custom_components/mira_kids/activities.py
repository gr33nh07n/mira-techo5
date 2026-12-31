"""Pure activity state transitions. Only the reviewed catalogue can supply copy."""

import random
import re
import unicodedata
from dataclasses import dataclass, replace

from .content import ANIMALS, HEROES, PLACES, PLOTS, POKEMON, QUIZ, TALES, Question

ROUNDS = 5
BANKS = {"quiz": QUIZ, "game": ANIMALS, "pokemon": POKEMON}
NAMES = {
    "pokemon": "Pokémon • Who am I?",
    "quiz": "Quick quiz",
    "game": "Guess the animal",
    "story": "Story time",
}
PICKS = {
    "a": 0,
    "one": 0,
    "1": 0,
    "first": 0,
    "b": 1,
    "two": 1,
    "2": 1,
    "second": 1,
    "c": 2,
    "three": 2,
    "3": 2,
    "third": 2,
}
NUMBERS = {
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "10": "ten",
    "30": "thirty",
    "60": "sixty",
}
ALIASES = {
    "fairies": "fairy",
    "babies": "baby",
    "families": "family",
    "princesses": "princess",
    "octopuses": "octopus",
    "snowmen": "snowman",
    "beaches": "beach",
    "friends": "friend",
    "elves": "elf",
    "ponies": "pony",
    "puppies": "puppy",
    "mice": "mouse",
    "butterflies": "butterfly",
    "heroes": "superhero",
    "superheroes": "superhero",
    "bunny": "rabbit",
    "bunnies": "rabbit",
    "kitty": "cat",
    "kittens": "kitten",
    "doggy": "dog",
    "doggies": "dog",
    "dino": "dinosaur",
    "dinos": "dinosaur",
    "witches": "witch",
    "foxes": "fox",
    "buses": "bus",
    "sheep": "sheep",
    "wolves": "wolf",
    "sea": "ocean",
    "woods": "forest",
    "magical": "magic",
    "mates": "friend",
    "teddy": "bear",
    "aeroplane": "plane",
}
FILLER = set(
    (
        "a an the and about with in on at to for of or who where out into under by "
        "can you i me my us want would like love please tell read make up give have "
        "let lets s it be this that some something once upon time little big tiny "
        "pink blue red green yellow purple funny happy silly nice friendly kind cute "
        "one two three 1 2 3 flying goes go going together called named story stories "
        "how what if there was is are were and then friends best good new"
    ).split()
)


def words(raw: str) -> str:
    text = (
        unicodedata.normalize("NFKC", raw).casefold().replace("’", "'").replace("'", "")
    )
    text = " ".join(re.findall(r"[^\W_]+", text))
    text = re.sub(r"^(?:alexa |hey alexa |okay nabu |ok nabu )", "", text)
    return re.sub(r" please$", "", text.removeprefix("please "))


def start(text: str) -> tuple[str, str] | None:
    """Match a launch, not an incidental word in a title or home command."""
    text = re.sub(r"^(?:can|could|would|will) (?:we|you|i) (?:please )?", "", text)
    text = re.sub(r"^(?:lets|let us|i want to|id like to) ", "", text)
    if text in ("mira kids", "open mira kids", "start mira kids"):
        return "menu", ""
    if re.fullmatch(
        r"(?:make|create|build|write) (?:me |us )?(?:a |our |my |an )?(?:own |interactive |short )*story",
        text,
    ):
        return "maker", ""
    if text == "story menu":
        return "stories", ""
    if text in ("choose a quiz", "quiz menu", "quizzes"):
        return "quizzes", ""
    if re.fullmatch(
        r"(?:(?:play|start|do|have|give me) )?(?:a |the |another )?"
        r"(?:pok[eé]mon(?: quiz| trivia| riddles| who am i)?|quiz (?:about|on) pok[eé]mon)",
        text,
    ):
        return "pokemon", ""
    if story_request := re.fullmatch(
        r"(?:(?:tell|read|make up|give|have|create)(?: me| us)? )?"
        r"(?:a |the |another |one more )?(?:bedtime )?(?:story|storytime|stories)"
        r"(?: (?:about|with|featuring|of)(?: (.*))?)?",
        text,
    ):
        return "story", story_request[1] or ""
    if re.fullmatch(
        r"(?:(?:play|start|do|have|give me) )?(?:a |the |another )?(?:quiz|trivia)(?: game)?|quiz me",
        text,
    ):
        return "quiz", ""
    if re.fullmatch(
        r"(?:(?:play|start|have) )?(?:a |the |another )?(?:game|guess the animal|animal game)",
        text,
    ):
        return "game", ""
    return None


def topic(text: str) -> tuple[str, ...]:
    """Reject unknown words even when mixed with a valid idea. Never quote a request."""
    if text in ("surprise", "surprise me", "anything", "you choose"):
        return (random.choice(tuple(HEROES)),)
    found = []
    for word in text.replace("t rex", "dinosaur").split():
        if word in FILLER:
            continue
        key = ALIASES.get(word, word)
        if key not in HEROES and key not in PLACES:
            key = key.removesuffix("s")
        if key not in HEROES and key not in PLACES:
            return ()
        if key not in found:
            found.append(key)
    if sum(k in PLACES for k in found) > 1 or sum(k in HEROES for k in found) > 2:
        return ()
    if not found and "friends" in text.split():
        return ("friend",)
    return tuple(found)


@dataclass(frozen=True)
class Activity:
    mode: str
    rounds: tuple[Question, ...] = ()
    score: int = 0
    choices: tuple[str, ...] = ()
    themes: tuple[str, ...] = ()
    tale: int = -1
    clue: bool = False
    reveal: str = ""
    place: str = ""
    lead: str = ""
    extra: str = ""


@dataclass(frozen=True)
class Turn:
    state: Activity | None
    title: str
    detail: str
    body: str
    nav: tuple[str, ...]
    speech: str
    reason: str
    listen: bool = True

    def page(self):
        assert self.state
        return {
            "title": self.title,
            "art": self.state.reveal
            or (f"story{self.state.tale}" if self.state.tale >= 0 else "story8"),
            "detail": self.detail,
            "body": self.body,
            "choices": self.state.choices,
            "nav": self.nav,
            "progress": min(1, (ROUNDS - len(self.state.rounds) + 1) / ROUNDS)
            if self.state.mode in BANKS
            else 0,
        }

    def actions(self):
        if not self.state:
            return set()
        return {
            *self.nav,
            "stop",
            *(f"pick{i}" for i in range(len(self.state.choices))),
        }


def menu() -> Turn:
    body = "What shall we play?"
    return Turn(
        Activity("menu", choices=("Quiz", "Animal game", "Story")),
        "Mira Kids",
        "Choose an activity",
        body,
        (),
        body + " A quiz, Guess the Animal or a story?",
        "menu",
    )


IDEAS = {
    1: (
        "Unicorn and troll",
        "Robot and rocket",
        "Dragon",
        "Fairy and elf",
        "Cat and dog",
        "Dinosaur",
        "Pirate and ship",
        "Princess and frog",
    ),
    2: (
        "Castle",
        "Forest",
        "Space",
        "Ocean",
        "Jungle",
        "Beach",
        "Garden",
        "School",
        "Island",
        "Mountain",
    ),
    4: tuple(k.title() for k in PLOTS),
}


def maker(s: Activity, *, more=False) -> Turn:
    """Rebuild a step from the approved answers retained so far."""
    if not s.themes:
        step, prompt = 1, "What is the story about?"

    elif not s.place:
        step, prompt = 2, "Where is the story set?"

    elif not s.lead:
        step, prompt = 3, "Who or what is the main character?"
        options = tuple(name.title() for name in s.themes)
        if len(options) == 1:
            options += ("Explorer" if s.themes[0] != "explorer" else "Fairy",)
    else:
        step, prompt = 4, "Is there anything else you'd like in the story?"
    if step in IDEAS:
        pairs = IDEAS[step]
        offset = (pairs.index(s.choices[0]) + 2) % len(pairs) if more else 0
        options = (*pairs[offset : offset + 2], "More ideas")
    tips = (
        "Say one or two ideas",
        "Choose a place",
        "Choose the lead",
        "Add a detail or say no",
    )
    nav = (
        ("back", "repeat", "menu") if step != 4 else ("back", "skip", "repeat", "menu")
    )
    examples = " or ".join(options[:2])
    invitation = "Or say no thanks." if step == 4 else "Or tell me your idea."
    return Turn(
        replace(s, choices=options),
        "Make a story",
        f"{step} of 4 • {tips[step - 1]}",
        prompt,
        nav,
        f"{prompt} Try {examples}. {invitation}",
        "create",
    )


def personalised(s: Activity) -> Turn:
    """Only catalogue keys reach this point. Keep the lead central to the plot."""
    plot = s.extra if s.extra in PLOTS else random.choice(tuple(PLOTS))
    version = 1 - s.tale if s.tale >= 0 else random.randrange(2)
    title, art, template = PLOTS[plot][version]
    cast = dict.fromkeys((s.lead, *s.themes))
    if s.extra in HEROES and s.extra not in PLOTS:
        cast[s.extra] = None
    lead = {
        "santa": "Santa",
        "rainbow": "The walking rainbow",
        "cake": "The talking cake",
    }.get(s.lead, "The " + s.lead)
    companions = [HEROES[k] for k in cast if k != s.lead]
    friends = [HEROES[s.lead], *companions]
    opening = (
        ", ".join(friends[:-1]) + " and " + friends[-1] if companions else friends[0]
    )
    body = f"{PLACES[s.place]}, {opening} " + template.format(lead=lead)
    return Turn(
        replace(
            s,
            choices=("Another", "Change detail", "Start again"),
            tale=version,
            reveal=f"story{art}",
        ),
        title,
        "Your story",
        body,
        ("back", "repeat", "menu"),
        body,
        "story",
        False,
    )


def maker_back(s: Activity) -> Turn:
    if s.tale >= 0:
        return maker(replace(s, extra="", tale=-1, reveal=""))
    if s.lead:
        return maker(replace(s, lead=""))
    if s.place:
        return maker(replace(s, place=""))
    if s.themes:
        return maker(Activity("maker"))
    return launch("stories")


def maker_answer(last: Turn, text: str, index: int | None) -> Turn:
    s = last.state
    if s.tale >= 0:
        if index == 0 or text in ("another", "another story", "again", "one more"):
            return personalised(s)
        if index == 1 or text in ("change detail", "change the ending"):
            return maker_back(s)
        if index == 2 or text in ("start again", "new story"):
            return maker(Activity("maker"))
        return replace(last, reason="retry")
    if index is not None:
        text = words(s.choices[index])
    if text in ("more", "more ideas", "other ideas") and "More ideas" in s.choices:
        return maker(s, more=True)
    text = text.removeprefix("yes ")
    text = re.sub(
        r"^(?:it is|its|the story is|i want it|id like it|i want there to be|i want|id like|can it be|can you make it|make it|i would like|please add|add|can there be|can we have|could we have|there should be|there is) ",
        "",
        text,
    )
    if not s.themes:
        keys = topic(text)
        if keys and all(k in HEROES for k in keys):
            return maker(replace(s, themes=keys))
    elif not s.place:
        place = re.sub(r"^(?:to be |be )?(?:set |takes place )?", "", text)
        place = re.sub(r"^(?:in |at |on |under |inside )?(?:a |an |the )?", "", place)
        place = {
            "woods": "forest",
            "moon": "lunar",
            "enchanted forest": "forest",
            "magic forest": "forest",
            "magical forest": "forest",
            "sea": "ocean",
            "outer space": "space",
            "magical land": "magic",
        }.get(place, place)
        if place in PLACES:
            return maker(replace(s, place=place))
    elif not s.lead:
        name = re.sub(
            r"^(?:the )?(?:main character (?:is|should be|to be)|let it be) ", "", text
        )
        keys = topic(name)
        if len(keys) == 1 and keys[0] in HEROES:
            return maker(replace(s, lead=keys[0]))
    else:
        detail = re.sub(
            r"^(?:to be |be |with |to have |include )?(?:a |an |the |some )?", "", text
        )
        if detail in (
            "no",
            "no thanks",
            "no thank you",
            "nothing",
            "nothing else",
            "thats all",
            "skip",
            "surprise me",
            "no more",
            "nope",
        ):
            return personalised(s)
        detail = {
            "magical": "magic",
            "fun": "funny",
            "silly": "funny",
            "make me laugh": "funny",
            "treasure hunt": "treasure",
            "birthday party": "birthday",
            "party": "birthday",
            "friends": "friendship",
            "song": "music",
            "singing": "music",
        }.get(detail, detail)
        if detail not in PLOTS:
            detail = ALIASES.get(detail, detail)
            if detail not in HEROES:
                detail = detail.removesuffix("s")
        if detail in PLOTS or detail in HEROES:
            return personalised(replace(s, extra=detail))
    return replace(
        last,
        reason="redirect",
        speech="Try one of these instead. " + " or ".join(s.choices) + ".",
    )


def ask_topic(rejected=False) -> Turn:
    choices = random.sample(
        (
            "Unicorns",
            "Trolls",
            "Dinosaurs",
            "Dragons",
            "Puppies",
            "Kittens",
            "Robots",
            "Space",
            "Fairies",
            "Pirates",
        ),
        3,
    )
    body = "Who or what shall the story be about?"
    say = body + " Pick one or two ideas, like unicorns and trolls."
    if rejected:
        body = "Let's choose a different idea. Try one of these."
        say = body + " " + choices[0] + ", " + choices[1] + " or " + choices[2] + "?"
    return Turn(
        Activity("story", choices=tuple(choices)),
        "Story time",
        "Choose a topic",
        body,
        ("repeat", "menu"),
        say,
        "redirect" if rejected else "context",
    )


def story(themes: tuple[str, ...], previous=-1) -> Turn:
    if not themes:
        return ask_topic(True)
    tale = random.choice([i for i in range(len(TALES)) if i != previous])
    title, template = TALES[tale]
    setting = next((PLACES[k] for k in themes if k in PLACES), "One morning")
    friends = " and ".join(HEROES[k] for k in themes if k in HEROES) or "two friends"
    body = template.format(setting=setting, friends=friends)
    return Turn(
        Activity(
            "story", choices=("Another", "New topic", "Menu"), themes=themes, tale=tale
        ),
        title,
        "Story time",
        body,
        ("repeat",),
        body,
        "story",
        False,
    )


def question(s: Activity, feedback="", reason="question") -> Turn:
    title = NAMES[s.mode]
    if not s.rounds:
        body = f"You scored {s.score} out of {ROUNDS}."
        s = replace(s, choices=("Play again", "Menu"))
        return Turn(
            s,
            title,
            feedback or "Finished",
            body,
            ("repeat",),
            (feedback + " " + body + " Would you like to play again?").strip(),
            reason,
        )
    q = s.rounds[0]
    if not s.choices:
        s = replace(s, choices=tuple(random.sample((q.answer, *q.other), 3)))
    body = q.clue if s.clue else q.prompt
    n = ROUNDS - len(s.rounds) + 1
    detail = f"{n} of {ROUNDS}   •   Score {s.score}"
    if feedback:
        detail = f"{feedback}  {n}/{ROUNDS}  Score {s.score}"
    a, b, c = s.choices
    say = (feedback + " " + body + f" {a}, {b} or {c}?").strip()
    nav = ("back" if s.clue else "clue", "skip", "repeat", "menu")
    return Turn(s, title, detail, body, nav, say, reason)


def launch(mode: str, context="") -> Turn:
    if mode == "menu":
        return menu()
    if mode == "stories":
        return Turn(
            Activity("stories", choices=("Make a story", "Quick story")),
            "Story time",
            "Choose a story",
            "Shall we make one together?",
            ("back",),
            "Would you like to make a story or hear a quick story?",
            "menu",
        )
    if mode == "maker":
        return maker(Activity("maker"))
    if mode == "story":
        return story(topic(context)) if context else ask_topic()
    if mode == "quizzes":
        return Turn(
            Activity("quizzes", choices=("Quick quiz", "Pokémon")),
            "Choose a quiz",
            "Five questions",
            "Which quiz shall we play?",
            ("back",),
            "Would you like a quick quiz or Pokémon?",
            "menu",
        )
    bank = BANKS[mode]
    return question(Activity(mode, rounds=tuple(random.sample(bank, ROUNDS))))


def picked(s: Activity, text: str) -> int | None:
    text = re.sub(
        r"^(?:i think (?:it is |its )?|the answer is |its |it is |number |option |answer |i choose |i pick )",
        "",
        text,
    )
    if text in PICKS:
        idx = PICKS[text]
        return idx if idx < len(s.choices) else None
    text = re.sub(r"^(?:a |the |an )", "", text)
    text = NUMBERS.get(text, text)
    if s.mode == "pokemon":
        text = {
            "mister mime": "mr mime",
            "far fetched": "farfetchd",
            "farfetched": "farfetchd",
            "female nidoran": "nidoran female",
            "male nidoran": "nidoran male",
            "nidoran f": "nidoran female",
            "nidoran m": "nidoran male",
        }.get(text, text)
    for i, choice in enumerate(s.choices):
        if text == words(choice).removeprefix("the "):
            return i
    return None


DECLINE_WORDS = frozenset(("no", "no thanks"))
STOP_WORDS = frozenset(
    (
        "stop",
        "quit",
        "finish",
        "done",
        "exit",
        "cancel",
        "stop playing",
        *DECLINE_WORDS,
        "end",
        "stop game",
        "stop the game",
        "stop quiz",
        "stop story",
        "stop this game",
        "stop this quiz",
        "end the game",
        "end the quiz",
        "end the story",
        "stop the quiz",
        "stop the story",
        "go home",
        "all done",
        "stop the music",
        "thats enough",
        "im done",
    )
)


def advance(last: Turn | None, raw: str, *, tap=False) -> Turn | None:
    """None alone permits normal home routing. Active play always consumes the turn."""
    text = raw if tap else words(raw)
    intent = None if tap else start(text)
    if not last or not last.state:
        if not intent:
            return None
        if len(raw) > 350:
            return ask_topic(True)
        return launch(*intent)
    s = last.state
    if s.mode == "maker" and s.lead and s.tale < 0 and text in DECLINE_WORDS:
        return personalised(s)
    if text in STOP_WORDS or (tap and text in ("release", "timeout")):
        return Turn(None, "", "", "", (), "Goodbye!", text if tap else "stop", False)
    if len(raw) > 350:
        return replace(last, reason="redirect")
    if text in ("menu", "main menu", "go to menu", "back to menu", "change game"):
        return menu()
    if text in (
        "repeat",
        "say again",
        "read again",
        "repeat that",
        "say that again",
        "read it again",
    ):
        if s.mode == "maker" and s.tale < 0 and last.reason == "redirect":
            return replace(
                last,
                speech=last.body + " " + " or ".join(s.choices) + ".",
                reason="repeat",
            )
        return replace(last, reason="repeat")
    if text in ("back", "go back", "previous"):
        if s.mode == "maker":
            return maker_back(s)
        if s.clue:
            return question(replace(s, clue=False, reveal=""))
        return ask_topic() if s.tale >= 0 else menu()
    if tap:
        index = (
            int(text[-1])
            if text in last.actions() and text.startswith("pick")
            else None
        )
    else:
        index = picked(s, text)
    if s.mode == "maker":
        if tap and index is None and text != "skip":
            return replace(last, reason="redirect")
        if intent and intent[0] == "story" and intent[1] and not s.themes:
            return maker_answer(last, intent[1], None)
        if intent and text != "another story":
            return launch(*intent)
        return maker_answer(last, text, index)
    if s.mode == "stories" and index is not None:
        return launch(("maker", "story")[index])
    if s.mode == "menu" and intent:
        return launch(*intent)
    if s.mode == "menu" and index is not None:
        return launch(("quizzes", "game", "stories")[index])
    if s.mode == "quizzes" and index is not None:
        return launch(("quiz", "pokemon")[index])
    if s.mode == "story":
        if s.tale >= 0:
            if index == 0 or text in (
                "next",
                "another",
                "again",
                "another one",
                "another story",
                "tell me another story",
                "yes",
            ):
                return story(s.themes, s.tale)
            if index == 1 or text in ("new topic", "change topic", "different topic"):
                return ask_topic()
            if index == 2:
                return menu()
        elif index is not None:
            return story(topic(words(s.choices[index])))
        if intent:
            return launch(*intent)
        return story(topic(text))
    if intent:
        return launch(*intent)
    if s.rounds:
        if text in (
            "hint",
            "clue",
            "a clue",
            "give me a clue",
            "give me a hint",
            "help",
        ):
            return question(replace(s, clue=True, reveal=""), reason="clue")
        if index is not None or text in (
            "skip",
            "next",
            "next question",
            "pass",
            "i dont know",
            "dont know",
        ):
            q = s.rounds[0]
            correct = index is not None and s.choices[index] == q.answer
            feedback = "Correct!" if correct else f"It was {q.answer}."
            if correct and s.mode == "pokemon":
                feedback = f"Yes, {q.answer}!"
            reason = "correct" if correct else "skip" if index is None else "incorrect"
            return question(
                replace(
                    s,
                    rounds=s.rounds[1:],
                    choices=(),
                    clue=False,
                    score=s.score + correct,
                    reveal=q.answer if s.mode == "game" else "star" if correct else "",
                ),
                feedback,
                reason,
            )
    elif s.mode in BANKS and (
        index == 0
        or text
        in (
            "yes",
            "again",
            "another",
            "play again",
            "yes please",
            "one more",
        )
    ):
        return launch(s.mode)
    elif index == 1:
        return menu()
    return replace(
        last,
        detail="Try one of the choices",
        speech="Choose an answer or say stop. "
        + (question(s).speech if s.rounds else last.body),
        reason="retry",
        listen=True,
    )
