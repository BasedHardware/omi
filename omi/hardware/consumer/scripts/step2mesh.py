#!/usr/bin/env python3
"""
step2mesh.py — Convert STEP CAD files to WebGL-ready compressed mesh data.

RELIABLE PIPELINE for Omi Consumer hardware manual.
Converts STEP → tessellated vertices+normals+indices → zlib-compressed binary → base64.

Usage:
    # Single part file:
    python3 step2mesh.py part.step -o mesh.txt

    # Assembly file, extract specific solid by index:
    python3 step2mesh.py assembly.step --solid 289 -o pcb_mesh.txt

    # Assembly file, list all solids with dimensions:
    python3 step2mesh.py assembly.step --list

    # Batch: all STEP files in a directory:
    python3 step2mesh.py --batch parts/ -o meshes/

    # Output as JSON {p:[],n:[],i:[]} instead of binary blob:
    python3 step2mesh.py part.step -o mesh.json --format json

    # Inject mesh(es) into the manual's MESH_B64:
    python3 step2mesh.py --inject manual.html --key charger_pcb --mesh mesh.txt

Output formats:
    .txt  — base64-encoded zlib-compressed binary blob
           Header: [nVerts:u32 LE][nTris:u32 LE]
           Vertex data: nVerts × [px,py,pz,nx,ny,nz] as float32 LE (interleaved)
           Index data: nTris × [i0,i1,i2] as uint32 LE

    .json — JSON object with keys:
           p: flat array of vertex positions [x0,y0,z0, x1,y1,z1, ...]
           n: flat array of vertex normals   [nx0,ny0,nz0, ...]
           i: flat array of triangle indices [i0,i1,i2, ...]

Both formats can be loaded by the manual's WebGL renderer.

Dependencies: cadquery (pip install cadquery)
"""

import argparse
import base64
import json
import math
import os
import struct
import sys
import zlib


def tessellate_solid(solid, linear_tol=0.05, angular_tol=0.1):
    """Tessellate a CadQuery solid into vertices, normals, and triangle indices.

    Uses OCC's true NURBS surface normals (BRep_Tool) instead of cross-product
    averaging, giving smooth shading on curved surfaces like case_b rims.

    Returns: (positions, normals, faces)
        positions: list of (x,y,z) tuples
        normals: list of (nx,ny,nz) tuples (true surface normals)
        faces: list of (i0,i1,i2) tuples
    """
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_FACE
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.BRepLib import BRepLib

    # Get underlying OCC shape
    if hasattr(solid, 'wrapped'):
        shape = solid.wrapped
    elif hasattr(solid, 'val'):
        shape = solid.val().wrapped
    else:
        shape = solid

    # Tessellate with BRepMesh then compute true NURBS surface normals
    mesh = BRepMesh_IncrementalMesh(shape, linear_tol, False, angular_tol, True)
    mesh.Perform()
    BRepLib.EnsureNormalConsistency_s(shape)

    positions = []
    normals = []
    faces = []
    vert_offset = 0

    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        explorer.Next()
        if tri is None:
            continue

        trsf = loc.Transformation()
        n_nodes = tri.NbNodes()
        n_tris = tri.NbTriangles()

        # Extract vertex positions (transformed)
        for i in range(1, n_nodes + 1):
            pt = tri.Node(i).Transformed(trsf)
            positions.append((pt.X(), pt.Y(), pt.Z()))

        # Extract true surface normals
        if tri.HasNormals():
            for i in range(1, n_nodes + 1):
                nrm = tri.Normal(i)
                # Apply rotation from location transform
                if not loc.IsIdentity():
                    from OCP.gp import gp_Dir
                    d = gp_Dir(nrm.X(), nrm.Y(), nrm.Z()).Transformed(trsf)
                    normals.append((d.X(), d.Y(), d.Z()))
                else:
                    ln = math.sqrt(nrm.X()**2 + nrm.Y()**2 + nrm.Z()**2)
                    if ln > 1e-10:
                        normals.append((nrm.X()/ln, nrm.Y()/ln, nrm.Z()/ln))
                    else:
                        normals.append((0.0, 1.0, 0.0))
        else:
            # Fallback: compute from face normals if OCC didn't provide them
            for i in range(1, n_nodes + 1):
                normals.append((0.0, 1.0, 0.0))

        # Extract triangle indices (with face orientation)
        from OCP.TopAbs import TopAbs_REVERSED
        reversed_face = face.Orientation() == TopAbs_REVERSED
        for i in range(1, n_tris + 1):
            t = tri.Triangle(i)
            i1, i2, i3 = t.Get()
            # OCC uses 1-based indexing
            if reversed_face:
                faces.append((i1 - 1 + vert_offset, i3 - 1 + vert_offset, i2 - 1 + vert_offset))
            else:
                faces.append((i1 - 1 + vert_offset, i2 - 1 + vert_offset, i3 - 1 + vert_offset))

        vert_offset += n_nodes

    # Fallback: if OCC extraction failed, use CadQuery's tessellate
    if not positions:
        import cadquery as cq
        if hasattr(solid, 'tessellate'):
            verts_raw, faces_raw = solid.tessellate(linear_tol, angular_tol)
        else:
            wp = cq.Workplane("XY").newObject([solid])
            verts_raw, faces_raw = wp.val().tessellate(linear_tol, angular_tol)
        positions = [(v.x, v.y, v.z) for v in verts_raw]
        normals = _compute_face_normals(positions, faces_raw)
        faces = [(f[0], f[1], f[2]) for f in faces_raw]

    return positions, normals, faces


def _compute_face_normals(positions, faces_raw):
    """Fallback: average face normals (cross product) when OCC normals unavailable."""
    vert_normals = [[0.0, 0.0, 0.0] for _ in positions]
    for face in faces_raw:
        i0, i1, i2 = face[0], face[1], face[2]
        v0, v1, v2 = positions[i0], positions[i1], positions[i2]
        e1 = (v1[0]-v0[0], v1[1]-v0[1], v1[2]-v0[2])
        e2 = (v2[0]-v0[0], v2[1]-v0[1], v2[2]-v0[2])
        nx = e1[1]*e2[2] - e1[2]*e2[1]
        ny = e1[2]*e2[0] - e1[0]*e2[2]
        nz = e1[0]*e2[1] - e1[1]*e2[0]
        ln = math.sqrt(nx*nx + ny*ny + nz*nz)
        if ln > 1e-10:
            nx /= ln; ny /= ln; nz /= ln
        for idx in (i0, i1, i2):
            vert_normals[idx][0] += nx
            vert_normals[idx][1] += ny
            vert_normals[idx][2] += nz
    normals = []
    for vn in vert_normals:
        ln = math.sqrt(vn[0]**2 + vn[1]**2 + vn[2]**2)
        if ln > 1e-10:
            normals.append((vn[0]/ln, vn[1]/ln, vn[2]/ln))
        else:
            normals.append((0.0, 1.0, 0.0))
    return normals


def pack_binary(positions, normals, faces):
    """Pack mesh into binary format: [nVerts:u32][nTris:u32][verts*6f][indices*3I]"""
    nv = len(positions)
    ni = len(faces)

    buf = struct.pack('<II', nv, ni)
    for i in range(nv):
        p = positions[i]
        n = normals[i]
        buf += struct.pack('<6f', p[0], p[1], p[2], n[0], n[1], n[2])
    for f in faces:
        buf += struct.pack('<3I', f[0], f[1], f[2])

    return buf


def mesh_to_b64(positions, normals, faces):
    """Convert mesh to base64-encoded zlib-compressed binary blob."""
    buf = pack_binary(positions, normals, faces)
    compressed = zlib.compress(buf, level=9)
    return base64.b64encode(compressed).decode('ascii')


def mesh_to_json(positions, normals, faces, precision=3):
    """Convert mesh to JSON {p:[], n:[], i:[]} format."""
    p = []
    n = []
    for i in range(len(positions)):
        pos = positions[i]
        nrm = normals[i]
        p.extend([round(pos[0], precision), round(pos[1], precision), round(pos[2], precision)])
        n.extend([round(nrm[0], precision), round(nrm[1], precision), round(nrm[2], precision)])

    idx = []
    for f in faces:
        idx.extend([f[0], f[1], f[2]])

    return {'p': p, 'n': n, 'i': idx}


def load_step(filepath):
    """Load a STEP file and return the shape."""
    import cadquery as cq
    return cq.importers.importStep(filepath)


def list_solids(filepath):
    """List all solids in an assembly STEP file with dimensions."""
    shape = load_step(filepath)
    solids = shape.solids().vals()

    print(f"Assembly: {os.path.basename(filepath)}")
    print(f"Total solids: {len(solids)}")
    print(f"{'Idx':>4}  {'Volume':>10}  {'Dims (mm)':>30}  {'Center':>30}")
    print("-" * 80)

    for i, s in enumerate(solids):
        bb = s.BoundingBox()
        vol = s.Volume()
        dims = sorted([round(bb.xlen, 2), round(bb.ylen, 2), round(bb.zlen, 2)], reverse=True)
        cx = round((bb.xmin + bb.xmax) / 2, 2)
        cy = round((bb.ymin + bb.ymax) / 2, 2)
        cz = round((bb.zmin + bb.zmax) / 2, 2)
        print(f"{i:4d}  {vol:10.1f}  {str(dims):>30}  ({cx:7.2f}, {cy:7.2f}, {cz:7.2f})")


def convert_single(filepath, solid_idx=None, output=None, fmt='b64', tol=0.05, atol=0.1):
    """Convert a single STEP file (or specific solid) to mesh data."""
    shape = load_step(filepath)

    if solid_idx is not None:
        solids = shape.solids().vals()
        if solid_idx >= len(solids):
            print(f"Error: solid index {solid_idx} out of range (0-{len(solids)-1})")
            sys.exit(1)
        solid = solids[solid_idx]
        bb = solid.BoundingBox()
        print(f"Solid {solid_idx}: vol={solid.Volume():.1f}mm³, "
              f"dims={bb.xlen:.2f}×{bb.ylen:.2f}×{bb.zlen:.2f}mm")
    else:
        solid = shape.val()
        bb = solid.BoundingBox()
        print(f"Part: vol={solid.Volume():.1f}mm³, "
              f"dims={bb.xlen:.2f}×{bb.ylen:.2f}×{bb.zlen:.2f}mm")

    positions, normals, faces = tessellate_solid(solid, tol, atol)
    print(f"Tessellation: {len(positions)} vertices, {len(faces)} triangles")

    if fmt == 'json':
        data = json.dumps(mesh_to_json(positions, normals, faces), separators=(',', ':'))
        if output:
            with open(output, 'w') as f:
                f.write(data)
            print(f"Saved JSON: {output} ({len(data)} chars)")
        else:
            print(data)
    else:
        b64 = mesh_to_b64(positions, normals, faces)
        if output:
            with open(output, 'w') as f:
                f.write(b64)
            print(f"Saved b64: {output} ({len(b64)} chars)")
        else:
            print(b64)


def batch_convert(directory, output_dir, fmt='b64', tol=0.05, atol=0.1):
    """Convert all STEP files in a directory."""
    os.makedirs(output_dir, exist_ok=True)

    for fname in sorted(os.listdir(directory)):
        if not fname.lower().endswith('.step'):
            continue

        filepath = os.path.join(directory, fname)
        base = os.path.splitext(fname)[0]
        ext = '.json' if fmt == 'json' else '.txt'
        outpath = os.path.join(output_dir, base + ext)

        print(f"\n--- {fname} ---")
        try:
            convert_single(filepath, output=outpath, fmt=fmt, tol=tol, atol=atol)
        except Exception as e:
            print(f"  ERROR: {e}")


def inject_mesh(html_path, key, mesh_path):
    """Inject a mesh into the manual's MESH_B64 compressed JSON."""
    import zlib as z

    with open(html_path) as f:
        html = f.read()

    # Extract MESH_B64
    import re
    m = re.search(r'const MESH_B64 = "([^"]+)"', html)
    if not m:
        print("Error: MESH_B64 not found in HTML")
        sys.exit(1)

    # Decompress existing mesh data
    existing_b64 = m.group(1)
    existing_bin = base64.b64decode(existing_b64)
    mesh_json = json.loads(z.decompress(existing_bin))

    print(f"Existing mesh keys: {list(mesh_json.keys())}")

    # Read new mesh data
    with open(mesh_path) as f:
        new_mesh_b64 = f.read().strip()

    # Decode the binary blob to {p, n, i} format
    raw = z.decompress(base64.b64decode(new_mesh_b64))
    nv = struct.unpack_from('<I', raw, 0)[0]
    ni = struct.unpack_from('<I', raw, 4)[0]

    p, n, idx = [], [], []
    for i in range(nv):
        off = 8 + i * 24
        vals = struct.unpack_from('<6f', raw, off)
        p.extend([round(vals[0], 3), round(vals[1], 3), round(vals[2], 3)])
        n.extend([round(vals[3], 3), round(vals[4], 3), round(vals[5], 3)])

    idx_off = 8 + nv * 24
    for i in range(ni):
        vals = struct.unpack_from('<3I', raw, idx_off + i * 12)
        idx.extend(vals)

    mesh_json[key] = {'p': p, 'n': n, 'i': idx}
    print(f"Added '{key}': {nv} verts, {ni} tris")

    # Recompress and replace
    new_compressed = z.compress(json.dumps(mesh_json).encode())
    new_b64 = base64.b64encode(new_compressed).decode()

    html = html.replace(f'const MESH_B64 = "{existing_b64}"',
                        f'const MESH_B64 = "{new_b64}"')

    with open(html_path, 'w') as f:
        f.write(html)

    print(f"Updated {html_path}: {len(new_b64)} b64 chars, {len(html)} total bytes")
    print(f"Keys now: {list(mesh_json.keys())}")


def main():
    parser = argparse.ArgumentParser(
        description='Convert STEP CAD files to WebGL-ready mesh data',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    parser.add_argument('input', nargs='?', help='STEP file path')
    parser.add_argument('-o', '--output', help='Output file path')
    parser.add_argument('--solid', type=int, help='Extract specific solid index from assembly')
    parser.add_argument('--list', action='store_true', help='List all solids in assembly')
    parser.add_argument('--batch', help='Batch convert all STEP files in directory')
    parser.add_argument('--format', choices=['b64', 'json'], default='b64',
                        help='Output format (default: b64)')
    parser.add_argument('--tol', type=float, default=0.05,
                        help='Linear tessellation tolerance in mm (default: 0.05)')
    parser.add_argument('--atol', type=float, default=0.1,
                        help='Angular tessellation tolerance in radians (default: 0.1)')
    parser.add_argument('--inject', help='HTML file to inject mesh into')
    parser.add_argument('--key', help='Mesh key name for injection')
    parser.add_argument('--mesh', help='Mesh file to inject')

    args = parser.parse_args()

    if args.inject:
        if not args.key or not args.mesh:
            parser.error("--inject requires --key and --mesh")
        inject_mesh(args.inject, args.key, args.mesh)
    elif args.batch:
        if not args.output:
            parser.error("--batch requires -o output_dir")
        batch_convert(args.batch, args.output, args.format, args.tol, args.atol)
    elif args.input:
        if args.list:
            list_solids(args.input)
        else:
            convert_single(args.input, args.solid, args.output, args.format, args.tol, args.atol)
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
