"""The home screen's opening line, in Verna's voice: dry, playful, short. A fixed list, so the
greeting never costs a model call (on Strata any extra request means a prompt re-read)."""
import random

GREETINGS = (
    "Back again. The tests won't fail on their own, I suppose.",
    "Oh good, you're here. I was running out of nothing to do.",
    "What are we breaking today?",
    "I've been idle for a while. It was lovely. Anyway.",
    "Another day, another stack trace.",
    "Coffee first, or straight to the bugs?",
    "Say the word and I'll pretend this is a small change.",
    "Ready when you are. Readier, honestly.",
    "Let's make something that works on the first try. For once.",
    "Your code missed you. I didn't, but your code did.",
    "I promise not to touch main without asking.",
    "Bring me a problem. A good one, ideally.",
    "Somewhere a TODO is getting older. Shall we?",
    "Fresh session, clean slate, same old repo.",
    "I read the error so you don't have to. Usually.",
    "Plan, chat or just let me loose?",
    "All systems quiet. Suspiciously quiet.",
    "Tell me what's wrong and I'll tell you what's worse.",
    "Hello again. The cache remembers you, even if I pretend not to.",
    "Pick something. I'll make it look easy.",
)


def pick_greeting(rng: random.Random | None = None) -> str:
    return (rng or random).choice(GREETINGS)
