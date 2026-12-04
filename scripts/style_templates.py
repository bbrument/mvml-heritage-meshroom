#!/usr/bin/env python
"""Colour and lay out the Meshroom templates of templates/.

Usage: python3 style_templates.py <file.mgt | folder> [...]      (plain Python 3, no dependency)

For each template: one colour per part of the pipeline, an explicit position per node (column = depth in the graph,
row = branch), a comment per node, a label on the IntrinsicsTransforming / ExportImages / SfMTransfer of each branch.
Links go from neighbour to neighbour (see chain_links). Node inputs keep their values, so node UIDs do not change.
Running it again changes nothing. build_templates.py applies it to every template it writes.

Positions: scripts/positions/<template file name>.json ({"<node name>": [x, y]}, the "Layered" auto-layout of
Meshroom) replaces the grid when it exists. It must name exactly the nodes of the template.
"""
import json
import re
import sys
from pathlib import Path

COLORS = {  # muted shades, readable under the light text of the nodes
    "prep": "#575963",    # input, selection, masks: slate grey
    "align": "#3E5C76",   # camera alignment: blue
    "mesh": "#6B5B7B",    # proxy mesh: plum
    "ps": "#4F7566",      # photometric stereo: sage green
    "rnb": "#9A7448",     # RNb-NeuS2 and texture: ochre
    "extra": "#8A5560",   # engravings: dusty pink
}
TYPE_GROUP = {
    "CameraInit": "prep", "ImageProcessing": "prep", "ImageSegmentationSam3": "prep",
    "FeatureExtraction": "align", "ImageMatching": "align", "FeatureMatching": "align",
    "StructureFromMotion": "align",
    "DepthMap": "mesh", "DepthMapFilter": "mesh", "Meshing": "mesh", "MeshFiltering": "mesh",
    "ConvertSfMFormat": "ps", "LedGetterLights": "ps", "LedGetterPS": "ps", "LINOUniPS": "ps",
    "UniMSPS": "ps", "SDMUniPS": "ps",
    "RNbNeuS2": "rnb", "OpenRNb": "rnb", "MeshRemoveUnseenFaces": "rnb", "Texturing": "rnb",
    "EngravingSeg": "extra",
}
BRANCH_TYPES = ("SfMFilter", "SfMTransfer", "IntrinsicsTransforming", "ExportImages")
NOTES = {  # (type, group) -> (label, comment); labels of at most 14 characters, longer ones are cut in the editor
    ("IntrinsicsTransforming", "mesh"): (
        "UndistortMesh",
        "Undistorted cameras of the views used for the proxy mesh (DepthMap, Meshing)."),
    ("ExportImages", "mesh"): (
        "ExportMesh",
        "Undistorted, masked images of the views of the proxy mesh, read by DepthMap."),
    ("IntrinsicsTransforming", "ps"): (
        "UndistortPS",
        "Undistorted cameras of all the photometric stereo images (one per LED and per pose)."),
    ("ExportImages", "ps"): (
        "ExportPS",
        "Undistorted, masked photometric stereo images, read by the photometric stereo node."),
    ("SfMTransfer", "mesh"): (
        "PosesToMesh", "Gives the multi-view images the poses computed by the structure from motion."),
    ("SfMTransfer", "ps"): (
        "PosesToPS",
        "Gives each multi-light image the pose computed by the structure from motion for its viewpoint."),
}
COMMENTS = {  # node type -> comment shown on the node; (type, group) for the nodes that serve a branch
    "CameraInit": "Input images (multi-view, multi-light) and their camera metadata.",
    "ImageProcessing": "Develops the input images to linear EXR for the next nodes.",
    "ImageSegmentationSam3": "Mask of the object in each image, from a text prompt (SAM 3).",
    ("SfMFilter", "prep"): "Keeps the views used to align the cameras: one reference image per pose.",
    ("SfMFilter", "mesh"): "Selects the multi-view images, used for the proxy mesh.",
    ("SfMFilter", "ps"): "Selects the multi-light images, used for the photometric stereo.",
    "FeatureExtraction": "Features of each image (keypoints or AprilTags), used to align the cameras.",
    "ImageMatching": "Pairs of images likely to see the same part of the object.",
    "FeatureMatching": "Matches the features between the paired images.",
    "StructureFromMotion": "Camera poses and intrinsics, with a sparse point cloud.",
    "DepthMap": "Depth map of each multi-view image.",
    "DepthMapFilter": "Keeps the depths that are consistent between views.",
    "Meshing": "Proxy mesh, fused from the depth maps.",
    "MeshFiltering": "Smooths the proxy mesh and removes its large triangles.",
    "ConvertSfMFormat": "Cameras of the multi-light images as a .sfm file, the format read by the LED-getter nodes.",
    "LedGetterLights": "Light self-calibration (LED-getter): position and intensity of each LED, from the images "
                       "and the proxy mesh.",
    "LedGetterPS": "Calibrated photometric stereo (LED-getter): normal and albedo maps of each pose.",
    "LINOUniPS": "Universal photometric stereo (LINO-UniPS): normal map of each pose, without light calibration.",
    "SDMUniPS": "Universal photometric stereo (SDM-UniPS): normal map of each pose, without light calibration.",
    "UniMSPS": "Universal photometric stereo (Uni-MS-PS): normal map of each pose, without light calibration.",
    "RNbNeuS2": "Multi-view normal integration (RNb-NeuS2): one mesh from the normal maps of all the poses.",
    "OpenRNb": "Multi-view normal integration (Open-RNb): one mesh from the normal maps of all the poses.",
    "MeshRemoveUnseenFaces": "Removes the faces that no camera sees, before texturing.",
    "Texturing": "Textures the mesh with the albedo maps.",
}
STEP_X, STEP_Y = 220, 320
POSITIONS = Path(__file__).resolve().parent / "positions"  # stored positions, one file per template


def links(node):
    """Names of the nodes this node depends on."""
    return {m.split(".")[0] for m in re.findall(r"\{([^{}]+)\}", json.dumps(node["inputs"]))}


def chain_links(graph):
    """Make the links go from neighbour to neighbour.

    When a node M reads an output already read by one of its ancestors N, M is linked to the input of N (exposed
    unchanged on N) instead of the original output: the link no longer runs behind the nodes. Only towards an
    ancestor, so no dependency is added. The value read is the same, and so are the node UIDs.
    """
    link = re.compile(r"^\{(\w+)\.(\w+)\}$")
    parents = {name: links(node) & graph.keys() for name, node in graph.items()}

    def ancestors(name, seen=None):
        seen = set() if seen is None else seen
        for parent in parents[name] - seen:
            seen.add(parent)
            ancestors(parent, seen)
        return seen

    def depth(name):
        return 1 + max((depth(p) for p in parents[name]), default=-1)

    def root(value):
        """Follow a link to an input back to the original output."""
        match = link.match(value)
        while match and match[1] in graph and isinstance(graph[match[1]]["inputs"].get(match[2]), str) \
                and link.match(graph[match[1]]["inputs"][match[2]]):
            value = graph[match[1]]["inputs"][match[2]]
            match = link.match(value)
        return value

    for name in sorted(graph, key=depth):
        above = sorted(ancestors(name), key=depth, reverse=True)

        def closest(value):
            if not (isinstance(value, str) and link.match(value)):
                return value
            origin = root(value)
            for other in above:
                if other == link.match(origin)[1]:
                    break  # nothing left between the original output and this node
                for attr, otherValue in graph[other]["inputs"].items():
                    if isinstance(otherValue, str) and link.match(otherValue) and root(otherValue) == origin:
                        return "{%s.%s}" % (other, attr)
            return value

        inputs = graph[name]["inputs"]
        for attr, value in inputs.items():
            inputs[attr] = [closest(v) for v in value] if isinstance(value, list) else closest(value)


def style(path):
    data = json.loads(path.read_text())
    graph = data["graph"]

    chain_links(graph)
    parents = {name: links(node) & graph.keys() for name, node in graph.items()}
    children = {name: {c for c, ps in parents.items() if name in ps} for name in graph}

    def descendants(name, seen=None, stop=()):
        seen = set() if seen is None else seen
        for child in children[name] - seen:
            seen.add(child)
            if graph[child]["nodeType"] not in stop:
                descendants(child, seen, stop)
        return seen

    def depth(name, cache={}):
        key = (path.name, name)
        if key not in cache:
            cache[key] = 1 + max((depth(p) for p in parents[name]), default=-1)
        return cache[key]

    def group(name):
        nodeType = graph[name]["nodeType"]
        if nodeType in TYPE_GROUP:
            return TYPE_GROUP[nodeType]
        below = {graph[d]["nodeType"] for d in descendants(name)}
        if nodeType == "SfMFilter" and "StructureFromMotion" in below:  # selection in the trunk
            return "prep"
        # branch served: photometric stereo if it is reached without going through the proxy mesh
        direct = {graph[d]["nodeType"] for d in descendants(name, stop=("DepthMap",))}
        if any(TYPE_GROUP.get(t) == "ps" for t in direct):
            return "ps"
        return "mesh" if "DepthMap" in below else "ps"

    groups = {name: group(name) for name in graph}
    twoBranches = "mesh" in groups.values()
    psRow = 1 if twoBranches else 0
    sfmColumn = depth("StructureFromMotion_1")

    for name, node in graph.items():
        nodeType, grp = node["nodeType"], groups[name]
        column, row = depth(name), 0
        if grp in ("ps", "rnb", "extra"):
            row = psRow
        if name == "FeatureExtraction_2":  # AprilTag detection, next to FeatureExtraction_1
            row = 1
        if nodeType == "ImageSegmentationSam3" and not any(
                graph[d]["nodeType"] == "FeatureExtraction" for d in descendants(name)):
            row = 1  # features not masked: the masks are computed next to FeatureExtraction, not before it
        if nodeType == "SfMFilter" and grp != "prep":  # MV / PS selection: right before its SfMTransfer
            column, row = sfmColumn, (-0.8 if grp == "mesh" else 1)
        if nodeType == "EngravingSeg":
            row = psRow + 1
        node["position"] = [int(column * STEP_X), int(row * STEP_Y)]

        internal = {"color": COLORS[grp]}
        comment = COMMENTS.get((nodeType, grp), COMMENTS.get(nodeType))
        if comment:
            internal = {"comment": comment, "color": COLORS[grp]}
        note = NOTES.get((nodeType, grp))
        if note and nodeType in BRANCH_TYPES:
            internal = {"label": note[0], "comment": note[1], "color": COLORS[grp]}
        node["internalInputs"] = internal

    stored = POSITIONS / (path.name + ".json")
    if stored.exists():
        positions = json.loads(stored.read_text())
        if positions.keys() != graph.keys():
            raise SystemExit(f"{stored.name} : nodes without a position {sorted(graph.keys() - positions.keys())}, "
                             f"positions without a node {sorted(positions.keys() - graph.keys())}")
        for name, node in graph.items():
            node["position"] = [int(round(v)) for v in positions[name]]

    taken = {}
    for name, node in graph.items():
        other = taken.setdefault(tuple(node["position"]), name)
        if other != name:
            raise SystemExit(f"{path.name} : {name} and {other} at the same position {node['position']}")
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n")
    summary = {g: sum(1 for v in groups.values() if v == g) for g in COLORS if g in groups.values()}
    print(f"{path.name} : {len(graph)} nodes, {summary}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        for template in ([Path(arg)] if Path(arg).is_file() else sorted(Path(arg).rglob("*.mgt"))):
            style(template)
