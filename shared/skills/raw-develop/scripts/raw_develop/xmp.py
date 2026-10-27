"""Read and write darktable XMP sidecars.

A sidecar written here carries a marker attribute so later runs can tell their
own files apart from sidecars a person edited in darktable. darktable rewrites
the whole sidecar when it saves an edit, which drops the marker.
"""

import base64
import re
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

MARKER = 'xmp:CreatorTool="raw-develop"'
REJECTED = -1
DEFAULT_IOP_ORDER_VERSION = 4
MASK_VERSION = 6

_ITEM = re.compile(r'<rdf:li\s+darktable:num="(\d+)"(.*?)/>', re.S)
_ATTR = re.compile(r'darktable:(\w+)="([^"]*)"')


class SidecarConflictError(Exception):
    """A sidecar exists that this tool did not write."""


@dataclass(frozen=True)
class Step:
    """One darktable history item.

    Attributes
    ----------
    operation : str
        darktable module name, such as ``exposure``.
    enabled : bool
        Whether the module is on.
    modversion : int
        Version of the module's parameter struct.
    params : bytes
        Packed module parameters.
    blendop_version : int
        Version of the blending parameter struct.
    blendop_params : str
        Blending parameters in darktable's text encoding, passed through unchanged.
    multi_name : str
        Instance label shown in darktable.
    multi_priority : int
        Instance index for modules with several instances.
    """

    operation: str
    enabled: bool
    modversion: int
    params: bytes
    blendop_version: int
    blendop_params: str
    multi_name: str = ""
    multi_priority: int = 0


@dataclass(frozen=True)
class MaskForm:
    """One darktable mask shape, as stored in ``masks_history``.

    Attributes
    ----------
    formid : int
        Shape id, referenced by module parameters and mask groups.
    kind : int
        darktable mask type flags, such as circle plus clone.
    name : str
        Label shown in darktable's mask manager.
    points : bytes
        Packed point structs.
    count : int
        Number of point structs in ``points``.
    source : bytes
        Packed clone or heal source position (two floats).
    """

    formid: int
    kind: int
    name: str
    points: bytes
    count: int
    source: bytes


def decode_params(text: str) -> bytes:
    """Decode a darktable parameter string.

    Parameters
    ----------
    text : str
        Either plain hex, or ``gz`` plus a two-digit ratio and base64 zlib data.

    Returns
    -------
    bytes
        The packed parameter struct.

    Examples
    --------
    >>> decode_params("4142")
    b'AB'
    """
    if text.startswith("gz"):
        return zlib.decompress(base64.b64decode(text[4:]))
    return bytes.fromhex(text)


def read_history(path: Path) -> list[Step]:
    """Return the active history of an XMP sidecar or a darktable export.

    Parameters
    ----------
    path : path-like
        A ``.xmp`` sidecar, or a JPEG exported by darktable, which embeds its history.

    Returns
    -------
    list of Step
        The last state of each module instance below ``history_end``, in history order.
    """
    text = path.read_bytes().decode("utf-8", errors="replace")
    end_match = re.search(r'darktable:history_end="(\d+)"', text)
    end = int(end_match.group(1)) if end_match else None
    active: dict[tuple[str, int], Step] = {}
    for item in _ITEM.finditer(text):
        if end is not None and int(item.group(1)) >= end:
            continue
        attrs = dict(_ATTR.findall(item.group(2)))
        step = Step(
            operation=attrs["operation"],
            enabled=attrs["enabled"] == "1",
            modversion=int(attrs["modversion"]),
            params=decode_params(attrs["params"]),
            blendop_version=int(attrs["blendop_version"]),
            blendop_params=attrs["blendop_params"],
            multi_name=attrs.get("multi_name", ""),
            multi_priority=int(attrs.get("multi_priority", "0")),
        )
        active[(step.operation, step.multi_priority)] = step
    return list(active.values())


def iop_order_version(path: Path) -> int:
    """Return the pipeline order version recorded in a sidecar or export.

    Parameters
    ----------
    path : path-like
        A ``.xmp`` sidecar or a darktable-exported JPEG.

    Returns
    -------
    int
        The ``iop_order_version`` attribute, or darktable 5's default when absent.
    """
    text = path.read_bytes().decode("utf-8", errors="replace")
    match = re.search(r'darktable:iop_order_version="(\d+)"', text)
    return int(match.group(1)) if match else DEFAULT_IOP_ORDER_VERSION


def render_sidecar(
    raw_name: str,
    steps: list[Step],
    rating: int,
    tags: list[str],
    order_version: int = DEFAULT_IOP_ORDER_VERSION,
    masks: Sequence[MaskForm] = (),
    apply_defaults: bool = False,
) -> str:
    """Render a darktable sidecar whose history is exactly ``steps``.

    Parameters
    ----------
    raw_name : str
        File name of the RAW the sidecar belongs to.
    steps : list of Step
        Full history, applied in order.
    rating : int
        Star rating 0-5, or -1 for darktable's rejected state.
    tags : list of str
        Hierarchical tags using ``|`` separators, shown in darktable's tagging module.
    order_version : int, optional
        Pipeline order version; defaults to darktable 5's default.
    masks : sequence of MaskForm, optional
        Mask shapes, attached to the last history item. Defaults to none.
    apply_defaults : bool, optional
        Let darktable add its default modules on load, as for a RAW without a
        sidecar. Defaults to False.

    Returns
    -------
    str
        The sidecar text.
    """
    items = "\n".join(
        f'     <rdf:li darktable:num="{i}" darktable:operation="{s.operation}"'
        f' darktable:enabled="{int(s.enabled)}" darktable:modversion="{s.modversion}"'
        f' darktable:params="{s.params.hex()}" darktable:multi_name="{s.multi_name}"'
        f' darktable:multi_name_hand_edited="0" darktable:multi_priority="{s.multi_priority}"'
        f' darktable:blendop_version="{s.blendop_version}"'
        f' darktable:blendop_params="{s.blendop_params}"/>'
        for i, s in enumerate(steps)
    )
    mask_items = "".join(
        f'\n     <rdf:li darktable:mask_num="{len(steps) - 1}" darktable:mask_id="{m.formid}"'
        f' darktable:mask_type="{m.kind}" darktable:mask_name="{m.name}"'
        f' darktable:mask_version="{MASK_VERSION}" darktable:mask_points="{m.points.hex()}"'
        f' darktable:mask_nb="{m.count}" darktable:mask_src="{m.source.hex()}"/>'
        for m in masks
    )
    masks_xml = f"<rdf:Seq>{mask_items}\n    </rdf:Seq>" if masks else "<rdf:Seq/>"
    flat = "".join(f"\n     <rdf:li>{t.split('|')[-1]}</rdf:li>" for t in tags)
    hierarchical = "".join(f"\n     <rdf:li>{t}</rdf:li>" for t in tags)
    return f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:lr="http://ns.adobe.com/lightroom/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
   {MARKER}
   xmp:Rating="{rating}"
   xmpMM:DerivedFrom="{raw_name}"
   darktable:xmp_version="5"
   darktable:raw_params="0"
   darktable:auto_presets_applied="{int(not apply_defaults)}"
   darktable:history_end="{len(steps)}"
   darktable:iop_order_version="{order_version}">
   <dc:subject>
    <rdf:Bag>{flat}
    </rdf:Bag>
   </dc:subject>
   <lr:hierarchicalSubject>
    <rdf:Bag>{hierarchical}
    </rdf:Bag>
   </lr:hierarchicalSubject>
   <darktable:masks_history>
    {masks_xml}
   </darktable:masks_history>
   <darktable:history>
    <rdf:Seq>
{items}
    </rdf:Seq>
   </darktable:history>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def is_managed(path: Path) -> bool:
    """Return whether a sidecar was written by this tool and not edited since.

    Parameters
    ----------
    path : path-like
        Sidecar path.

    Returns
    -------
    bool
        True when the sidecar carries the marker this tool writes.
    """
    return MARKER in path.read_text(encoding="utf-8", errors="replace")


def write_sidecar(path: Path, text: str, force: bool = False) -> bool:
    """Write a sidecar unless a person owns the one already there.

    Parameters
    ----------
    path : path-like
        Sidecar path, conventionally ``<raw file name>.xmp``.
    text : str
        Sidecar contents from :func:`render_sidecar`.
    force : bool, optional
        Overwrite a sidecar this tool did not write. Defaults to False.

    Returns
    -------
    bool
        True when the file changed, False when it already held ``text``.

    Raises
    ------
    SidecarConflictError
        If a sidecar without this tool's marker exists and ``force`` is False.
    """
    if path.exists():
        if not force and not is_managed(path):
            raise SidecarConflictError(
                f"{path.name} was edited outside raw-develop; pass --force to replace it"
            )
        if path.read_text(encoding="utf-8") == text:
            return False
    path.write_text(text, encoding="utf-8")
    return True
