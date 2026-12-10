# Trial MAC: shell element interpolation (MAC-MAPPING-02/03)

Status: EXPLORATORY. Every placement in Trial MAC is an unconfirmed assumption, and this method does not change that.
Neither method is a registration, a mode pair or evidence, and MAC never selects a placement or an orientation.

## Where it is

On the MAC / Points page, open the card **Trial MAC under unconfirmed placements (exploratory)** and choose the
**Mapping method**:

| Method | What each measured point takes | When a placement is used |
|---|---|---|
| Nearest FE node (default, unchanged) | the U3 of the nearest FE node of the assumed face | every point inside the FE outline, within half a mesh diagonal of its node, and on a node of its own |
| Shell element interpolation | U3 interpolated by the shape functions of the S4, S4R, S8R or S8R5 element of the assumed face that holds the point | every point inside the FE outline and inside exactly one conforming shell element; nothing is extrapolated |

Both methods place the measured grid in the same 40 fixed ways (2 faces x 4 quarter turns x 5 positions), in the same
order and with the same family grouping.

## Shell element interpolation

1. Choose **Shell element interpolation**. Until the next steps are complete, **Run trial MAC** stays off and says why.
   Nothing falls back to the nearest node.
2. Click **Choose INP...** and select the INP that the ODB was solved from. The program:
   - reads the file without changing it;
   - takes the S4, S4R, S8R and S8R5 elements and counts all other element types, which are left out;
   - checks every instance that holds such elements against the FE package read in this session: the instance name
     (compared without case), the same set of node labels, and every node coordinate within single-precision round-off.
   The program refuses an INP that cannot be read, rotates an instance, uses `*Include`, `*System`, node or element
   generation or `input=`, or does not match the package.
3. Read the INP's name, SHA-256 and element counts, and the topology limitation (below). Then tick **Statement: I state
   that this INP is the topology source of this ODB.** A new INP choice is never ticked in advance.
4. Run. The INP content is hashed again before the calculation and after it. If the INP changed, the result is
   refused, the INP choice is cleared and no value is shown.

### Topology limitation

Matching node labels and coordinates do not prove that the ODB was solved from this INP's element topology, because
the extracted FE package holds no element connectivity. Your statement records which INP you chose as the topology
source; it is not independent proof. The result, the manifest and the README all state this limitation.

## What the result shows

- **Mapping method of this result**: the method, the points accepted, the element types used and left out, the shell
  elements on each face, the INP and its SHA-256, your statement, the coordinate check, the acceptance rule and the
  topology limitation.
- **Point mapping of every placement**: as before. Under element interpolation, **Different FE nodes**, **RMS
  distance** and **Max distance** show **N/A**, because no point is mapped to a node.
- **Points of the chosen placement** (element interpolation only): for every point, its FE element, its natural
  coordinates xi and eta, the support nodes with their weights, and its state. In a rejected placement, every point
  shows whether it lay in one conforming shell element, together with the placement's exact rejection reasons. Such
  points show no element, no xi, eta or weights.
- The family matrices, the matrix of one placement and the shape comparison are unchanged. The shape picture names the
  FE values "interpolated at the points".

A new analysis, another file or another modal set removes the values and the INP choice.

## Export

**Export all Trial MAC...** writes the result shown, in the format of its method:

| | Nearest FE node | Shell element interpolation |
|---|---|---|
| Schema | `trial-mac-export/1` (unchanged) | `trial-mac-export/2` |
| `point_mapping.csv` | assumed FE node per point | assumed shell element, xi, eta, support nodes and weights per point; never one FE node |
| `interpolation_weights.csv` | not present | one row for each support node and weight of every mapped point |
| `placements.csv` | node counts and distances | mapping method and points in one shell element; no node distances |
| `manifest.json` | sources and assumptions | additionally `mapping`: method, acceptance, topology limitation, INP (file, path, size, SHA-256, verified at export, acknowledged), element types, coordinate check; `points_are_fe_nodes: false` |
| README | nearest-node assumptions | the method, the INP, the statement and the limitation |

Rejected placements carry no element, coordinates or weights. The export refuses a result whose mapping records are
incomplete or inconsistent, for example:

- a point without an element;
- weights that do not sum to one;
- missing natural coordinates;
- a point recorded as an FE node;
- methods that differ between placements;
- an INP identity that is missing or not acknowledged.

Before the archive is written, and again before it takes its name, the export checks both source files and the INP.
A change in any of them leaves no file and removes the values. As before, the export never replaces an existing file.

## Not covered

- Faces of solid elements (C3D8I, C3D20R), triangles (S3), S4R5, curved or non-planar shells, and rotated instances. A
  point in a triangle counts as not being in a shell element, so its placement is rejected.
- Topology identity beyond node labels and coordinates. See the topology limitation.
- Choosing an INP reads and checks it in the window's own thread. A very large INP makes the window wait while it is
  read.
