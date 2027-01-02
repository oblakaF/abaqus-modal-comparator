# Trial MAC: element interpolation (MAC-MAPPING-02/03/05/06)

Status: EXPLORATORY. Every placement in Trial MAC is an unconfirmed assumption, and the mapping methods do not change
that. No method is a registration, a mode pair or evidence, and MAC never selects a placement or an orientation.

## Where it is

On the MAC / Points page, open the card **Trial MAC under unconfirmed placements (exploratory)** and choose the
**Mapping method**:

| Method | What each measured point takes | When a placement is used |
|---|---|---|
| Nearest FE node (default, unchanged) | the U3 of the nearest FE node of the assumed face | every point inside the FE outline, within half a mesh diagonal of its node, and on a node of its own |
| Shell element interpolation | U3 interpolated by the shape functions of the S4, S4R, S8R or S8R5 element of the assumed face that holds the point | every point inside the FE outline and inside exactly one conforming shell element; nothing is extrapolated |
| Solid element surface interpolation | U3 interpolated on the external face of the C3D8, C3D8R or C3D8I element of the assumed face that holds the point (the four-node restriction of the brick's trilinear shape functions) | every point inside the FE outline and on exactly one conforming external solid face; nothing is extrapolated |

All methods place the measured grid in the same 40 fixed ways (2 faces x 4 quarter turns x 5 positions), in the same
order and with the same family grouping. The two interpolation methods never fall back to another method.

## Choosing the INP (shell or solid method)

1. Choose **Shell element interpolation** or **Solid element surface interpolation**. Until the next steps are complete,
   **Run trial MAC** stays off and says why.
2. Click **Choose INP...** and select the INP that the ODB was solved from. The INP is read and checked in the
   background, so the window keeps working. While the check runs, **Cancel** stops it and nothing of it is kept. A
   new analysis, another file, another modal set or another method also discards a running check.
3. The check reads the file without changing it and compares it with the FE package read in this session: the
   instance name (compared without case), the same set of node labels, and every node coordinate within
   single-precision round-off.
   - Shell method: the S4, S4R, S8R and S8R5 elements are used; all other element types are counted and left out.
   - Solid method: the INP must hold a single plate of C3D8, C3D8R or C3D8I elements in one instance, and the FE
     package must hold no other instance. Every brick must have a positive Jacobian at its corners and centre.
   - Both methods refuse an INP that cannot be read, rotates an instance, uses `*Include`, `*System`, node or element
     generation or `input=`, or does not match the package.
4. Read the INP's name, SHA-256 and element counts, and the limitations (below). Then tick **Statement: I state that
   this INP is the topology source of this ODB.** A new INP choice is never ticked in advance. An INP is checked for
   one method; after a change of method it must be chosen again.
5. Run. The INP content is hashed again before the calculation and after it. If the INP changed, the result is
   refused, the INP choice is cleared and no value is shown.

### How the solid surface is found

For each assumed face (T: the FE plane of largest Z, B: smallest Z), the external element faces on that plane are found
from the connectivity and the coordinates, never from a fixed Abaqus face number. A face is used only when all four
corners are on the plane, no other element shares it, the rest of its element is on the inner side, and its Abaqus
node order turns about the inward normal. Every FE node of the plane must belong to such a face. Otherwise the run is
refused with the reason.

### Limitations

- **Topology:** matching node labels and coordinates do not prove that the ODB was solved from this INP's element
  topology, because the extracted FE package holds no element connectivity. Your statement records which INP you
  chose as the topology source; it is not independent proof.
- **C3D8I:** the interpolation reconstructs only the nodal, compatible displacement field. The element's internal
  incompatible-mode contribution is not in the nodal output and is not reconstructed.

The card, the result, the manifest and the README state these limitations.

## What the result shows

- **Mapping method of this result**: the method, the points accepted, the element types, the elements or external
  faces on each face, the INP and its SHA-256, your statement, the coordinate check, the acceptance rule and the
  limitations. For the solid method it also shows the solid instance and the Abaqus face identifiers (S1 ... S6) used
  on each face.
- **Point mapping of every placement**: as before. Under interpolation, **Different FE nodes**, **RMS distance** and
  **Max distance** show **N/A**, because no point is mapped to a node.
- **Points of the chosen placement** (interpolation only): for every point, its FE element, for the solid method its
  Abaqus face, its natural coordinates xi and eta, the support nodes with their weights, and its state. In a rejected
  placement, every point shows whether it lay in one conforming element or external face, together with the
  placement's exact rejection reasons. Such points show no element, face, xi, eta or weights.
- The family matrices, the matrix of one placement and the shape comparison are unchanged. The shape picture names the
  FE values "interpolated at the points".

A new analysis, another file or another modal set removes the values and the INP choice.

## Export

**Export all Trial MAC...** writes the result shown, in the format of its method:

| | Nearest FE node | Shell element interpolation | Solid element surface interpolation |
|---|---|---|---|
| Schema | `trial-mac-export/1` (unchanged) | `trial-mac-export/2` (unchanged) | `trial-mac-export/3` |
| `point_mapping.csv` | assumed FE node per point | assumed shell element, xi, eta, support nodes and weights | assumed solid element, Abaqus face, xi, eta, support nodes and weights |
| `interpolation_weights.csv` | not present | one row per support node and weight | the same, with the element and Abaqus face |
| `placements.csv` | node counts and distances | method and points in one shell element | method and points on one external solid face |
| `manifest.json` | sources and assumptions | `mapping`: method, acceptance, topology limitation, INP (file, path, size, SHA-256, verified at export, acknowledged), element types, coordinate check; `points_are_fe_nodes: false` | as /2 with `element_kind`, solid types and instance, external faces and Abaqus face identifiers per face, and the C3D8I limitation |
| README | nearest-node assumptions | the method, the INP, the statement and the limitation | the method, the INP, the statement and both limitations |

The weights in the archive rebuild the exported FE values at the points. Rejected placements carry no element, face,
coordinates or weights. The export refuses a result whose mapping records are incomplete or inconsistent, for
example:

- a point without an element, or without its Abaqus face (solid);
- an Abaqus face other than S1 ... S6;
- weights that do not sum to one;
- missing natural coordinates;
- a point recorded as an FE node;
- methods that differ between placements, or solid faces in a shell or nearest-node result;
- an INP identity that is missing, not acknowledged, or checked for another element kind;
- a C3D8I result without its limitation.

Before the archive is written, and again before it takes its name, the export checks both source files and the INP.
A change in any of them leaves no file and removes the values. As before, the export never replaces an existing file.

## Not covered

- Sandwiches and other assemblies of several solid instances, C3D20 and C3D20R, triangles (S3) and wedges, S4R5,
  curved or non-planar surfaces, and rotated instances. A point in a triangle counts as not being in a shell element,
  so its placement is rejected.
- Topology identity beyond node labels and coordinates. See the topology limitation.
- The C3D8I incompatible modes. See the C3D8I limitation.
