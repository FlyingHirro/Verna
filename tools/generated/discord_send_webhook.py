SCHEMA = {'type': 'function', 'function': {'name': 'discord_send_webhook', 'description': "Sends a message to a Discord channel using a Webhook URL. Useful for Verna to 'post' things or send quick notifications.", 'parameters': {'properties': {'avatar_url': {'type': 'string'}, 'message': {'type': 'string'}, 'username': {'type': 'string'}, 'webhook_url': {'type': 'string'}}, 'required': ['webhook_url', 'message'], 'type': 'object'}}}
IMPORTS = ''
IMPLEMENTATION = 'import requests\n\ndef run(args: dict) -> str:\n    """\n    Sends a message to a Discord channel using a Webhook URL.\n\n    Args:\n        webhook_url (str): The Discord Webhook URL to send the message to.\n        message (str): The content of the message.\n        username (str, optional): Override the default webhook username.\n        avatar_url (str, optional): Override the default webhook avatar URL.\n\n    Returns:\n        str: A status message indicating success or failure.\n    """\n    webhook_url = args.get(\'webhook_url\')\n    message = args.get(\'message\')\n    username = args.get(\'username\', \'Verna\')\n    avatar_url = args.get(\'avatar_url\', None)\n\n    if not webhook_url:\n        return "Error: Missing \'webhook_url\'."\n    if not message:\n        return "Error: Missing \'message\'."\n\n    payload = {\n        "content": message,\n        "username": username\n    }\n    if avatar_url:\n        payload["avatar_url"] = avatar_url\n\n    try:\n        response = requests.post(webhook_url, json=payload)\n        if response.status_code in [200, 204]:\n            return f"Successfully sent message to Discord via webhook! (Status: {response.status/100})"\n        else:\n            return f"Failed to send message. Status: {response.status_code}, Response: {response.text}"\n    except Exception as e:\n        return f"An error occurred while sending the Discord message: {str(e)}"'


import requests

def _run(args: dict) -> str:
    """
    Sends a message to a Discord channel using a Webhook URL.

    Args:
        webhook_url (str): The Discord Webhook URL to send the message to.
        message (str): The content of the message.
        username (str, optional): Override the default webhook username.
        avatar_url (str, optional): Override the default webhook avatar URL.

    Returns:
        str: A status message indicating success or failure.
    """
    webhook_url = args.get('webhook_url')
    message = args.get('message')
    username = args.get('username', 'Verna')
    avatar_url = args.get('avatar_url', None)
    if not webhook_url:
        return "Error: Missing 'webhook_url'."
    if not message:
        return "Error: Missing 'message'."
    payload = {'content': message, 'username': username}
    if avatar_url:
        payload['avatar_url'] = avatar_url
    try:
        response = requests.post(webhook_url, json=payload)
        if response.status_code in [200, 204]:
            return f'Successfully sent message to Discord via webhook! (Status: {response.status_code / 100})'
        else:
            return f'Failed to send message. Status: {response.status_code}, Response: {response.text}'
    except Exception as e:
        return f'An error occurred while sending the Discord message: {str(e)}'


def run(args: dict) -> str:
    resultado = _run(args or {})
    if resultado is None:
        return "Error: this tool's implementation returned nothing. It must return a string."
    return resultado if isinstance(resultado, str) else str(resultado)
