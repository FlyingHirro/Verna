from tools.toolkit_support import schema, prop

SCHEMA = schema("interactive_menu", "Ask the user to choose using arrow keys/Enter or custom free text in the Verna interface. Escape cancels. Waits for the user's actual response.", {
    "question": prop(), "options": prop("array", items={"type": "string"}, minItems=1, maxItems=12),
    "allow_custom": prop("boolean", description="Default true"),
}, ["question", "options"])


def run(args):
    return "Error: interactive_menu needs an active Verna UI callback"
