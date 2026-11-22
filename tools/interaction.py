from tools.toolkit_support import schema, prop

SCHEMA = schema("interactive_menu", "Ask the user a question and wait for their real answer in a dialog. Prefer this tool over a question or numbered choices in chat when missing information, a preference or a decision is needed to continue. Offer a few useful options, or omit options for an open-ended question. Do not ask when the request is already clear. Escape cancels; cancellation is not an answer or approval.", {
    "question": prop(description="One concise, self-contained question for the user.", minLength=1, maxLength=2000),
    "options": prop("array", description="Usually 2–4 short choices. Omit or use [] for free text only.",
                    items={"type": "string", "minLength": 1, "maxLength": 1000}, maxItems=12, uniqueItems=True),
    "allow_custom": prop("boolean", description="Allow the user to write their own answer (default true).", default=True),
}, ["question"])


def validate(args):
    """One contract for model calls and desktop/mobile interaction delivery."""
    question = args.get('question')
    options = args.get('options', [])
    allow_custom = args.get('allow_custom', True)
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ValueError('question must contain 1..2000 characters')
    if (not isinstance(options, list) or len(options) > 12
            or any(not isinstance(x, str) or not x.strip() or len(x) > 1000 for x in options)):
        raise ValueError('options must contain at most 12 nonempty strings of up to 1000 characters')
    if type(allow_custom) is not bool:
        raise ValueError('allow_custom must be a boolean')
    options = [option.strip() for option in options]
    if len(set(options)) != len(options):
        raise ValueError('options must be unique')
    if not options and not allow_custom:
        raise ValueError('Supply options or enable allow_custom so the user can answer')
    return {'question': question.strip(), 'options': options, 'allow_custom': allow_custom}


def run(args):
    return "Error: interactive_menu needs an active Verna UI callback"
