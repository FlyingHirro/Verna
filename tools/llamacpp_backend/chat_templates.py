"""Small, explicit compatibility fixes for older embedded chat templates."""
import re


def gemma_thinking_template(template):
    """Prefill Gemma's native thought channel, including after tool responses.

    Older Gemma 4 GGUFs leave the enabled generation prefix unconstrained and
    omit it after tools. Some also join the thinking token directly to the
    system instructions. Keep it on its own line, as in Gemma's prompt format.
    """
    prefix, marker, suffix = template.rpartition('{%- if add_generation_prompt -%}')
    if not marker or 'ns.prev_message_type' not in suffix:
        return template
    pattern = r"(\{%[-]?\s*if not enable_thinking\s*\|\s*default\(false\)\s*[-]?%\}\s*\{\{[-]?\s*'<\|channel>thought\\n<channel\|>'\s*[-]?\}\}\s*)(\{%[-]?\s*endif\s*[-]?%\})"
    fixed, count = re.subn(pattern, lambda m: m[1] + "{%- else -%}{{- '<|channel>thought\\n' -}}" + m[2], suffix, count=1)
    if not count:
        return template
    prefix = prefix.replace("{{- '<|think|>' -}}", "{{- '<|think|>\\n' -}}", 1)
    # Some templates already put the channel outside the model-turn condition,
    # so it also runs after tools. Appending another prefix there duplicates it.
    match = re.search(pattern, suffix)
    controls = re.findall(r'\{%[-]?\s*(if|endif)\b', suffix[:match.start()])
    nested = controls.count('if') > controls.count('endif')
    return prefix + marker + fixed + ((
        "\n{%- if add_generation_prompt and enable_thinking | default(false) "
        "and ns.prev_message_type == 'tool_response' -%}{{- '<|channel>thought\\n' -}}{%- endif -%}") if nested else '')
