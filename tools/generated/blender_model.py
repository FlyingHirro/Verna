SCHEMA = {'type': 'function', 'function': {'name': 'blender_model', 'description': 'Create primitives, modify named mesh transforms, export GLB/OBJ, and render PNG previews with local Blender. Requires a .blend path; uses tools.blender_support.', 'parameters': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['create', 'modify', 'export', 'preview']}, 'blend_file': {'type': 'string'}, 'object_name': {'type': 'string'}, 'primitive': {'type': 'string', 'enum': ['cube', 'sphere', 'cylinder', 'cone', 'torus', 'plane']}, 'location': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}, 'rotation': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}, 'scale': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3}, 'output_path': {'type': 'string'}, 'blender_path': {'type': 'string'}, 'overwrite': {'type': 'boolean'}, 'timeout': {'type': 'number', 'minimum': 10, 'maximum': 300}}, 'required': ['action', 'blend_file'], 'additionalProperties': False}}}
IMPORTS = ''
IMPLEMENTATION = 'from tools.blender_support import run_model\nreturn run_model(args)'


def _run(args):
    from tools.blender_support import run_model
    return run_model(args)


def run(args: dict) -> str:
    resultado = _run(args or {})
    if resultado is None:
        return "Error: this tool's implementation returned nothing. It must return a string."
    return resultado if isinstance(resultado, str) else str(resultado)
