"""Run bounded Blender background jobs for the generated blender_model tool."""
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from tools.execution_control import wait_process

DEFAULT_BLENDER = Path(__file__).resolve().parents[1] / '.runtime' / 'blender' / 'blender-4.5.15-windows-x64' / 'blender.exe'
MARKER = 'VERNA_BLENDER_RESULT:'

BLENDER_SCRIPT = r'''
import bpy
import json
import math
import sys
from mathutils import Vector

job = json.load(open(sys.argv[sys.argv.index('--') + 1], encoding='utf-8'))
action = job['action']
blend = job['blend_file']
output = job.get('output_path')

if action == 'create':
    bpy.ops.wm.read_factory_settings(use_empty=True)
    primitive = job['primitive']
    creators = {
        'cube': bpy.ops.mesh.primitive_cube_add,
        'sphere': bpy.ops.mesh.primitive_uv_sphere_add,
        'cylinder': bpy.ops.mesh.primitive_cylinder_add,
        'cone': bpy.ops.mesh.primitive_cone_add,
        'torus': bpy.ops.mesh.primitive_torus_add,
        'plane': bpy.ops.mesh.primitive_plane_add,
    }
    creators[primitive]()
    obj = bpy.context.object
    obj.name = job['object_name']
elif action in {'modify', 'export', 'preview'}:
    bpy.ops.wm.open_mainfile(filepath=blend)
    obj = bpy.data.objects.get(job['object_name']) if job.get('object_name') else None
else:
    raise ValueError('Unknown action')

if action in {'create', 'modify'}:
    if obj is None or obj.type != 'MESH':
        raise ValueError('Named mesh object not found')
    for key, attribute in (('location','location'),('rotation','rotation_euler'),('scale','scale')):
        if key in job:
            value = job[key]
            setattr(obj, attribute, [math.radians(v) for v in value] if key == 'rotation' else value)
    bpy.ops.wm.save_as_mainfile(filepath=blend)
elif action == 'export':
    if output.lower().endswith('.glb'):
        bpy.ops.export_scene.gltf(filepath=output, export_format='GLB')
    else:
        bpy.ops.wm.obj_export(filepath=output, export_selected_objects=False)
elif action == 'preview':
    meshes = [item for item in bpy.context.scene.objects if item.type == 'MESH']
    if not meshes:
        raise ValueError('No mesh objects to preview')
    points = [item.matrix_world @ Vector(corner) for item in meshes for corner in item.bound_box]
    center = sum(points, Vector()) / len(points)
    radius = max((point-center).length for point in points)
    distance = max(4.0, radius * 3.3)
    camera_data = bpy.data.cameras.new('Verna preview camera')
    camera = bpy.data.objects.new('Verna preview camera', camera_data)
    bpy.context.scene.collection.objects.link(camera)
    camera.location = center + Vector((distance, -distance, distance * .75))
    direction = center - camera.location
    camera.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    bpy.context.scene.camera = camera
    light_data = bpy.data.lights.new('Verna preview light', 'AREA')
    light_data.energy = 1100
    light_data.shape = 'DISK'
    light_data.size = max(4.0, radius * 2)
    light = bpy.data.objects.new('Verna preview light', light_data)
    bpy.context.scene.collection.objects.link(light)
    light.location = center + Vector((distance, -distance / 2, distance * 1.5))
    light.rotation_euler = (center - light.location).to_track_quat('-Z', 'Y').to_euler()
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = output
    scene.render.film_transparent = False
    bpy.ops.render.render(write_still=True)

print('VERNA_BLENDER_RESULT:' + json.dumps({
    'action': action, 'blend_file': blend, 'output_path': output,
    'objects': [item.name for item in bpy.context.scene.objects if item.type == 'MESH'],
}))
'''


def _vector(value, name):
    if not isinstance(value, list) or len(value) != 3 or any(
            isinstance(x, bool) or not isinstance(x, (int, float)) or
            not math.isfinite(x) or abs(x) > 1_000_000 for x in value):
        raise ValueError(f'{name} must be three finite numbers with magnitude <= 1000000')
    return [float(x) for x in value]


def _path(value, suffixes, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name} is required')
    path = Path(value).expanduser().absolute()
    if path.suffix.lower() not in suffixes:
        raise ValueError(f'{name} must end with one of {sorted(suffixes)}')
    return path


def run_model(args):
    try:
        if not isinstance(args, dict):
            raise ValueError('Arguments must be an object')
        action = args.get('action')
        if action not in {'create', 'modify', 'export', 'preview'}:
            raise ValueError('action must be create, modify, export or preview')
        blend = _path(args.get('blend_file'), {'.blend'}, 'blend_file')
        if action != 'create' and not blend.is_file():
            raise ValueError(f'Blend file not found: {blend}')
        if action == 'create' and blend.exists() and not args.get('overwrite'):
            raise ValueError('Blend file exists; set overwrite=true or choose a new path')
        primitive = args.get('primitive', 'cube')
        if action == 'create' and primitive not in {'cube','sphere','cylinder','cone','torus','plane'}:
            raise ValueError('Unsupported primitive')
        name = args.get('object_name', 'Model')
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError('object_name must be 1..80 characters')
        job = {'action':action, 'blend_file':str(blend), 'object_name':name, 'primitive':primitive}
        for key in ('location','rotation','scale'):
            if key in args:
                job[key] = _vector(args[key], key)
        if action == 'export':
            output = _path(args.get('output_path') or str(blend.with_suffix('.glb')),
                           {'.glb','.obj'}, 'output_path')
        elif action == 'preview':
            output = _path(args.get('output_path') or str(blend.with_suffix('.png')),
                           {'.png'}, 'output_path')
        else:
            output = None
        if output is not None:
            if output.exists() and not args.get('overwrite'):
                raise ValueError('Output file exists; set overwrite=true or choose a new path')
            output.parent.mkdir(parents=True, exist_ok=True)
            job['output_path'] = str(output)
        if action == 'create':
            blend.parent.mkdir(parents=True, exist_ok=True)
        binary = args.get('blender_path') or os.environ.get('VERNA_BLENDER_PATH') or (
            str(DEFAULT_BLENDER) if DEFAULT_BLENDER.is_file() else shutil.which('blender'))
        if not binary or not Path(binary).is_file():
            raise ValueError('Blender executable not found; set blender_path or VERNA_BLENDER_PATH')
        timeout = args.get('timeout', 120)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout):
            raise ValueError('timeout must be a finite number')
        timeout = max(10, min(300, float(timeout)))
        with tempfile.TemporaryDirectory(prefix='verna-blender-') as temp:
            temp = Path(temp)
            script = temp / 'job.py'
            config = temp / 'job.json'
            script.write_text(BLENDER_SCRIPT, encoding='utf-8')
            config.write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
            with (temp / 'stdout').open('w+b') as stdout, (temp / 'stderr').open('w+b') as stderr:
                proc = subprocess.Popen([str(binary), '--background', '--factory-startup',
                    '--python', str(script), '--', str(config)], stdout=stdout, stderr=stderr,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                timed_out = wait_process(proc, timeout)
                stdout.seek(0)
                stderr.seek(0)
                out = stdout.read(100_000).decode('utf-8', 'replace')
                err = stderr.read(4_000).decode('utf-8', 'replace')
        if timed_out:
            return json.dumps({'error':'Blender operation timed out; inspect output files before retrying',
                               'timed_out':True, 'blend_file':str(blend),
                               'output_path':str(output) if output else None})
        if proc.returncode != 0:
            return json.dumps({'error':'Blender exited with an error', 'exit_code':proc.returncode,
                               'stderr':err[-1500:], 'stdout':out[-1500:]}, ensure_ascii=False)
        line = next((item[len(MARKER):] for item in reversed(out.splitlines()) if item.startswith(MARKER)), None)
        if not line:
            return json.dumps({'error':'Blender produced no completion marker', 'stdout':out[-1500:]})
        result = json.loads(line)
        artifact = blend if action in {'create','modify'} else output
        if not artifact or not artifact.is_file() or artifact.stat().st_size == 0:
            return json.dumps({'error':'Blender reported success without the expected artifact',
                               'result':result}, ensure_ascii=False)
        result['artifact_bytes'] = artifact.stat().st_size
        result['blender_version'] = '4.5.15' if Path(binary) == DEFAULT_BLENDER else None
        return json.dumps(result, ensure_ascii=False)
    except (ValueError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return json.dumps({'error':str(exc)}, ensure_ascii=False)
