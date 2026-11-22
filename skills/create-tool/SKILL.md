---
description: Use when Hiro asks for a tool or capability Verna lacks, or a generated tool fails and needs repair: builds a validated Python tool with live reload.
when: create a tool, new tool, make a tool, fix the tool, generated tool, nova ferramenta, criar ferramenta, crie uma ferramenta, crie uma tool, criar tool, consertar a ferramenta
---
# Criar ou atualizar uma tool

Use this workflow when the user requests a missing capability or a reusable tool,
or when an existing generated tool needs repair. There is no `create_tool` tool.
Use the existing file and code tools to run this skill's bundled script.

1. Inspect the available tools first to avoid duplicating a capability. Identify
   inputs, output, dependencies and the behavior the user requested. Read an
   existing generated tool before updating it. Native tools in `tools/` can be
   edited with `file_ops`; native code changes need a Verna restart.
2. Prepare a UTF-8 JSON specification outside `tools/generated`, using `file_ops`
   write or `write_file` with a native `dados` object. For example:

   ```json
   {
     "acao": "criar",
     "name": "greet_user",
     "tool_description": "Return a greeting for the supplied name.",
     "parameters": {
       "type": "object",
       "properties": {"name": {"type": "string"}},
       "required": ["name"],
       "additionalProperties": false
     },
     "implementation": "return 'Hello, ' + args['name']"
   }
   ```

   Names must be snake_case, 2..48 lowercase letters/digits/underscores, starting
   with a letter. Supply the complete Python BODY of `run(args)` or helper code
   plus a complete `def run(args):`. Include actual import statements and return
   a string on every path. Declare every argument read in `parameters.properties`.
   Do not send saved SCHEMA/IMPORTS/IMPLEMENTATION metadata or the generated
   wrapper as implementation; the validator builds those. No TODOs or ellipses.
3. Run `scripts/manage_tool.py` from this skill's directory with the specification
   path. Resolve paths from the absolute skill directory returned by `skills`
   read, independently of the active project. Use `execute_code` with
   `language="python"`; invoke the script with the same Python interpreter:

   ```python
   import subprocess
   import sys
   result = subprocess.run(
       [sys.executable, ABSOLUTE_SCRIPT_PATH, ABSOLUTE_SPEC_PATH],
       capture_output=True, text=True, encoding='utf-8')
   print(result.stdout)
   print(result.stderr)
   if result.returncode:
       raise RuntimeError('Tool installation failed; inspect the validator error')
   ```

   Replace the two path variables with paths you actually resolved. Declare
   `resources={"read":[ABSOLUTE_SPEC_PATH],"write":[ABSOLUTE_TARGET_PATH]}` on
   `execute_code`, where the target is the application directory's
   `tools/generated/<name>.py`. These paths let the runtime reject a file that
   changes while approval is pending. Honor normal file/code confirmations.
4. To update, set `acao="atualizar"` and the existing `name`; provide only fields
   being changed. Omitted description, schema, imports and implementation are
   preserved. For a small helper repair, use `function_name` and a complete
   `function_source` instead of `implementation`. The function must already
   exist at the implementation's top level. Built-in tools cannot be overwritten
   by this script. Inspect validation errors and correct the specification.
5. The script validates Python and JSON Schema, saves atomically and rolls back
   a failed import. Verna refreshes its own registry after code/command execution
   and process-session polling, including commands that yielded. Check the tool
   result's `generated_tools` report for reload errors, then use `load_tools` to
   inspect and load the new/updated schema before invoking it. If a command is
   still running, poll it to completion first. A restart is unnecessary for
   generated tools. Every generated-tool invocation still requires confirmation.
6. Save and run meaningful tests using `run_tests`, including the requested
   behavior and invalid inputs. Registration and static validation alone do not
   verify external effects. Test effects only within the user's authorized scope.
   Report the saved tool path, test results and any unverified external behavior.

This skill grants no additional permissions. Scripts run only through an explicit
code/command call. Never work around a declined confirmation through another tool.
