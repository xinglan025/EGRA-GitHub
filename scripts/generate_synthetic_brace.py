"""Generate the original schematic brace. Build with NumPy and trimesh 4.8.3."""

import argparse
from pathlib import Path

import numpy as np
import trimesh
from trimesh.exchange.gltf import export_glb
from trimesh.visual.material import PBRMaterial
from trimesh.visual.texture import TextureVisuals


def ribbon(radius_x, radius_z, center_y, height, thickness, start, end):
    """A solid elliptical ribbon around the vertical axis."""
    angles = np.radians(np.linspace(start, end, 31))
    vertices = []
    for angle in angles:
        for depth, vertical in ((0, -1), (0, 1), (thickness, 1), (thickness, -1)):
            vertices.append(((radius_x - depth) * np.sin(angle),
                             center_y + vertical * height / 2,
                             (radius_z - depth) * np.cos(angle)))

    faces = []
    for index in range(len(angles) - 1):
        for side in range(4):
            corner = 4 * index + side
            adjacent = 4 * index + (side + 1) % 4
            faces.extend(((corner, adjacent, adjacent + 4), (corner, adjacent + 4, corner + 4)))
    last = 4 * (len(angles) - 1)
    faces.extend(((0, 2, 1), (0, 3, 2), (last, last + 1, last + 2), (last, last + 2, last + 3)))
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
    mesh.fix_normals()
    return mesh


def rail(start, end, width, depth):
    start, end = np.asarray(start), np.asarray(end)
    direction = end - start
    length = np.linalg.norm(direction)
    along = direction / length
    across = np.cross(along, (0, 0, 1))
    across /= np.linalg.norm(across)
    transform = np.eye(4)
    transform[:3, :3] = np.column_stack((across, along, np.cross(across, along)))
    transform[:3, 3] = (start + end) / 2
    return trimesh.creation.box(extents=(width, length, depth), transform=transform)


def hinge(center_x, radius, width):
    transform = trimesh.geometry.align_vectors((0, 0, 1), (1, 0, 0))
    transform[:3, 3] = (center_x, 0, -0.015)
    return trimesh.creation.cylinder(radius=radius, height=width, sections=32, transform=transform)


def make_scene():
    scene = trimesh.Scene()
    parts = {}

    def add(name, part, mesh, color):
        material = PBRMaterial(name=name, baseColorFactor=(*color, 255), roughnessFactor=0.80, metallicFactor=0.10)
        mesh.visual = TextureVisuals(material=material)
        scene.add_geometry(mesh, node_name=name, geom_name=name)
        parts[name] = part

    shell_color = (45, 86, 99)
    rail_color = (71, 115, 128)
    pivot_color = (92, 126, 143)
    cap_color = (52, 65, 75)
    band_color = (40, 49, 58)

    add("Upper wrap shell", "frame", ribbon(1.04, .72, 2.12, .57, .14, 67, 293), shell_color)
    add("Lower wrap shell", "frame", ribbon(.89, .63, -2.03, .55, .13, 66, 294), shell_color)
    for sign, side in ((-1, "Left"), (1, "Right")):
        add(f"{side} upper rail", "frame",
            rail((sign * .82, .13, -.035), (sign * .99, 2.39, .035), .24, .25), rail_color)
        add(f"{side} lower rail", "frame",
            rail((sign * .82, -.13, -.035), (sign * .85, -2.26, .035), .23, .25), rail_color)
        add(f"{side} hinge housing", "frame", hinge(sign * .85, .39, .25), pivot_color)
        add(f"{side} hinge cap", "frame", hinge(sign * 1.01, .245, .10), cap_color)
        add(f"{side} hinge fastener", "frame", hinge(sign * 1.068, .065, .032), pivot_color)

    add("Front tension strap", "strap", ribbon(1.03, .78, 1.39, .38, .10, -112, 112), band_color)
    add("Lower retention band", "retention", ribbon(.91, .68, -1.36, .30, .085, -115, 115), band_color)

    add("Cushion mounting bridge", "frame",
        rail((.52, .60, .49), (.90, .67, .01), .18, .14), shell_color)
    pad = trimesh.creation.icosphere(subdivisions=3, radius=1.0)
    pad.apply_scale((.34, .53, .16))
    pad.apply_translation((.52, .60, .57))
    add("Front medial cushion pad", "cushion", pad, (170, 138, 101))

    return scene, parts


def write_model(output):
    scene, parts = make_scene()

    def tag_components(tree):
        tree["asset"]["extras"] = {
            "provenance": "Original procedural schematic brace. No source CAD or participant assets.",
            "purpose": "Illustrative component inspection. Not a manufacturing or clinical model.",
        }
        for node in tree["nodes"]:
            if "mesh" in node:
                node["extras"] = {"partId": parts[node["name"]]}

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(export_glb(scene, include_normals=True, tree_postprocessor=tag_components))


if __name__ == "__main__":
    model_dir = Path(__file__).resolve().parents[1] / "frontend" / "assets" / "models"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path,
                        default=model_dir / "knee-brace-synthetic.glb")
    write_model(parser.parse_args().output)
