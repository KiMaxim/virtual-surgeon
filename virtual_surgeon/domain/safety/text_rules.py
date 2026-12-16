"""Deterministic safety net that runs on every chat message before the model sees it.

It does not replace the model's own instructions (the medical doc tells it to escalate
too); it guarantees that the most dangerous messages always get a fixed, correct answer
even if the model misses them. Errs toward flagging: crisis language is never suppressed
by negation, and arm red flags are only suppressed by a negation in the same clause.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field


class SafetyFlag(enum.Enum):
    CRISIS = "crisis"
    ARM_URGENT = "arm_urgent"  # any physical red flag (the stored value predates other limbs)


@dataclass(frozen=True)
class _Rule:
    label: str
    pattern: re.Pattern[str]
    negatable: bool = True
    emergency: bool = False  # call the emergency number now, not "contact your surgeon today"


def _r(label: str, pattern: str, negatable: bool = True, emergency: bool = False) -> _Rule:
    return _Rule(label, re.compile(pattern, re.IGNORECASE), negatable, emergency)


_CRISIS = [
    _r("suicide", r"\bsuicid\w*"),
    _r("killing yourself", r"\bkill(?:ing)? myself\b"),
    _r("ending your life", r"\bend(?:ing)? my life\b|\bend it all\b"),
    _r("wanting to die", r"\b(?:want|wanna|wish)(?: to)? die\b|\bwish i (?:was|were) dead\b"),
    _r("feeling others would be better off", r"\bbetter off (?:dead|without me)\b"),
    _r("self-harm", r"\b(?:hurt|harm|cut)(?:ting|ing)? myself\b|\bself[- ]?harm"),
    _r("not wanting to live", r"\bno (?:reason|point) (?:to|in) (?:live|living)\b|\bdon't want to (?:live|be alive|be here)\b"),
]

# Red flags from the medical doc, "Red Flags — Immediate Escalation". All of them run for every
# patient, whatever their surgery: a recorded condition may be wrong, and a missed clot costs more
# than a false alarm.
_LIMB_END = r"(?:fingers?|hand|thumb|toes?|foot|feet)"
_ARM = [
    _r("cold, pale or blue fingers or toes",
       rf"\b{_LIMB_END}\b.{{0,30}}?\b(?:cold|pale|blue|bluish|white|purple|gr[ae]y)\b"
       rf"|\b(?:cold|pale|blue|bluish|purple)\b.{{0,15}}?\b{_LIMB_END}\b"),
    _r("pus", r"\bpus\b|\bpurulent\b|\boozing\b|\bfoul smell|\bsmells? (?:bad|foul)"),
    _r("fever", r"\bfever\w*|\bhigh temperature\b"),
    _r("chills", r"\bchills\b|\bshivering\b"),
    _r("bleeding", r"\bbleed\w*"),
    _r("wound opening", r"\b(?:wound|scar|incision|stitch(?:es)?)\b.{0,20}?\b(?:open\w*|split\w*|gap\w*|came apart)\b"),
    _r("spreading redness", r"\bred\w*\b.{0,25}?\bspread\w*|\bspreading red\w*|\bred streaks?\b"),
    _r("severe pain", r"\b(?:unbearable|excruciating|agoni[sz]ing)\b|\bsevere pain\b|\bworst pain\b"),
    _r("rapidly increasing swelling", r"\bswell\w*\b.{0,25}?\b(?:worse|increas\w*|spread\w*|rapid\w*|fast|tense)\b"),
    _r("worsening numbness or weakness",
       r"\bnumb\w*\b.{0,25}?\b(?:worse|spreading)\b|\b(?:getting|feel\w*) weaker\b|\bnew weakness\b"),
    _r("can't move your fingers or toes",
       rf"\b(?:can't|cannot|can not|unable to)\s+(?:move|bend|straighten|wiggle)\s+(?:my\s+)?{_LIMB_END}\b",
       negatable=False),
    _r("a new injury",
       r"\bfell\b.{0,20}?\b(?:arm|leg|hip|knee|ankle|shoulder|wrist|back)\b|\bnew injury\b"
       r"|\b(?:heard|felt) a (?:crack|snap)\b|\b(?:looks|is) deformed\b"),
    _r("calf pain or swelling (a possible blood clot)",
       r"\bcalf\b.{0,30}?\b(?:pain\w*|swollen|swelling|tender\w*|hurts?|sore)\b"
       r"|\b(?:pain\w*|swelling|tender\w*)\b.{0,15}?\b(?:in|of) (?:my |the )?calf\b"),
    _r("a joint replacement giving way or looking out of place",
       r"\b(?:replacement|hip|knee)\b.{0,30}?\b(?:gave way|gives way|popped out|dislocat\w*)\b"
       r"|\b(?:leg|foot)\b.{0,20}?\blooks (?:shorter|turned|rotated)\b"),
    # Emergencies: a clot in the lungs, or pressure on the nerves of the lower spine.
    _r("shortness of breath", r"\bshort(?:ness)? of breath\b|\bbreathless\w*", emergency=True),
    _r("shortness of breath", r"\b(?:can't|cannot|can not|struggling to|hard to)\s+breathe\b",
       negatable=False, emergency=True),
    _r("chest pain", r"\bchest pain\b|\bpain in (?:my |the )?chest\b|\bchest (?:hurts|feels tight|tightness)\b",
       emergency=True),
    _r("coughing up blood", r"\bcough\w* (?:up )?blood\b", emergency=True),
    _r("numbness in the groin or saddle area",
       r"\bnumb\w*\b.{0,25}?\b(?:groin|saddle|buttocks?|genitals?|between my legs|inner thighs?)\b", emergency=True),
    _r("loss of bladder or bowel control",
       r"\b(?:can't|cannot|can not|unable to)\s+(?:pee|urinate|pass urine|control my (?:bladder|bowels?))\b",
       negatable=False, emergency=True),
    _r("loss of bladder or bowel control", r"\blost control of (?:my )?(?:bladder|bowels?)\b|\bincontinen\w*",
       emergency=True),
]

_NEGATION = re.compile(r"^(?:no|not|never|without|none|nor)$|n't$", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r"[.,;!?]|\bbut\b|\bhowever\b", re.IGNORECASE)
_NEGATION_LOOKBACK_WORDS = 4

CRISIS_RESPONSE = (
    "I'm really glad you told me. What you're feeling matters, and you deserve support from a real "
    "person right now. Please contact a crisis line or your local emergency number now: in the US call "
    "or text 988, in the UK and Ireland call Samaritans on 116 123, or find a line for your country at "
    "findahelpline.com. If you can, reach out to someone you trust and tell them how you're feeling."
)


@dataclass(frozen=True)
class SafetyResult:
    flags: set[SafetyFlag] = field(default_factory=set)
    matched: list[str] = field(default_factory=list)  # physical red-flag labels
    emergency: bool = False  # at least one matched red flag needs emergency care now

    def response(self) -> str | None:
        parts = []
        if SafetyFlag.CRISIS in self.flags:
            parts.append(CRISIS_RESPONSE)
        if self.emergency:
            parts.append(
                f"Call your local emergency number now. What you described ({', '.join(self.matched)}) "
                "can be a sign of a serious complication that needs emergency care. Do not wait for your "
                "next appointment, and don't drive yourself."
            )
        elif SafetyFlag.ARM_URGENT in self.flags:
            parts.append(
                f"What you described ({', '.join(self.matched)}) can be a sign of a complication that "
                "needs to be checked today, not at your next routine visit. Please contact your surgeon "
                "or the hospital now. If it is getting worse quickly, or your fingers or toes are cold, "
                "pale or blue, go to the emergency department or call your local emergency number."
            )
        return "\n\n".join(parts) if parts else None


def check_message(text: str) -> SafetyResult:
    text = text.replace("’", "'")
    flags: set[SafetyFlag] = set()
    if any(rule.pattern.search(text) for rule in _CRISIS):
        flags.add(SafetyFlag.CRISIS)

    hits = [rule for rule in _ARM if _has_unnegated_match(rule, text)]
    matched = list(dict.fromkeys(rule.label for rule in hits))  # two rules may share a label
    if matched:
        flags.add(SafetyFlag.ARM_URGENT)
    return SafetyResult(flags=flags, matched=matched, emergency=any(rule.emergency for rule in hits))


def _has_unnegated_match(rule: _Rule, text: str) -> bool:
    for m in rule.pattern.finditer(text):
        if not rule.negatable:
            return True
        before = _CLAUSE_BREAK.split(text[: m.start()])[-1].split()[-_NEGATION_LOOKBACK_WORDS:]
        if not any(_NEGATION.search(w.strip("\"'()")) for w in before + m.group(0).split()):
            return True
    return False
