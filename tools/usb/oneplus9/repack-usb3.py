#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Repack a verified OnePlus 9 Android boot v2 image for a SuperSpeed trial."""

import argparse
import gzip
import hashlib
from pathlib import Path
from struct import pack, unpack_from

MAX_BOOT_BYTES = 201_326_592
BOARD = b"oneplus,lemonade"
EARLY_GADGET = b"phone-ncm.sh"
OLD_SPEED = b"printf 'high-speed\\n' > \"$gadget/max_speed\""
NEW_SPEED = OLD_SPEED.replace(b"high-speed", b"super-speed")
SECTION_SIZE_FIELDS = (8, 16, 24, 1632, 1648)
WRAPPER = "/soc@0/usb@a6f8800"
DWC3 = WRAPPER + "/usb@a600000"
GCC = "/soc@0/clock-controller@100000"
GCC_USB30_PRIM_MASTER_CLK = 173
GCC_USB30_PRIM_MOCK_UTMI_CLK = 176
HS_PHY = "/soc@0/phy@88e3000"
PHY = "/soc@0/phy@88e8000"
PHY_IN = PHY + "/ports/port@1/endpoint"
PHY_OUT = PHY + "/ports/port@0/endpoint"
DWC3_SS = DWC3 + "/ports/port@1/endpoint"
PORT = "/pmic-glink/connector@0/ports/port@1"
CONNECTOR = PORT + "/endpoint"
L1 = "/soc@0/rsc@18200000/regulators-0/ldo1"
L6 = "/soc@0/rsc@18200000/regulators-0/ldo6"


def aligned(length, boundary):
    return (length + boundary - 1) // boundary * boundary


def boot_id(sections):
    digest = hashlib.sha1()
    for section in sections:
        digest.update(section)
        digest.update(pack("<I", len(section)))
    return digest.digest()


def load_boot(data):
    if len(data) < 4096 or data[:8] != b"ANDROID!":
        raise ValueError("Missing Android boot image header.")
    page, version = unpack_from("<II", data, 36)
    if (page, version) != (4096, 2):
        raise ValueError("Expected Android boot v2 with 4096-byte pages.")

    header = data[:page]
    sizes = [unpack_from("<I", header, field)[0] for field in SECTION_SIZE_FIELDS]
    if sizes[2] or sizes[3] or not sizes[0] or not sizes[1] or not sizes[4]:
        raise ValueError("Boot image section layout differs from the LE2110 baseline.")
    sections = []
    offset = page
    for size in sizes:
        end = offset + size
        if end > len(data):
            raise ValueError("Boot sections exceed the input length.")
        sections.append(data[offset:end])
        offset = aligned(end, page)
    if offset != len(data) or boot_id(sections) != header[576:596]:
        raise ValueError("Boot image length or section checksum did not verify.")
    if not sections[0].endswith(sections[-1]):
        raise ValueError("Appended and separate device trees must agree.")
    return page, header, sections


def dt_properties(blob):
    magic, length, nodes, names = unpack_from(">4I", blob)
    names_size, nodes_size = unpack_from(">2I", blob, 32)
    if (
        magic != 0xD00DFEED or length != len(blob) or
        names + names_size > length or nodes + nodes_size > length
    ):
        raise ValueError("Device tree header or section bounds are invalid.")
    table = blob[names:names + names_size]
    properties = {}
    parents = []
    cursor = nodes
    while cursor < nodes + nodes_size:
        token = unpack_from(">I", blob, cursor)[0]
        cursor += 4
        if token == 1:
            end = blob.index(0, cursor, nodes + nodes_size)
            parents.append(blob[cursor:end].decode("ascii"))
            properties["/".join(parents) or "/"] = {}
            cursor = aligned(end + 1, 4)
        elif token == 2:
            parents.pop()
        elif token == 3:
            size, name_index = unpack_from(">II", blob, cursor)
            cursor += 8
            name_end = table.index(0, name_index)
            key = table[name_index:name_end].decode("ascii")
            properties["/".join(parents) or "/"][key] = blob[cursor:cursor + size]
            cursor = aligned(cursor + size, 4)
        elif token == 9:
            if parents:
                raise ValueError("Unbalanced device tree nodes.")
            return properties
        elif token != 4:
            raise ValueError("Unsupported device tree token.")
    raise ValueError("Device tree has no end marker.")


def require_lemonade(tree):
    if tree["/"]["compatible"].split(b"\0")[0] != BOARD:
        raise ValueError("Expected a non-Pro OnePlus 9 device tree")


def usb_properties(tree):
    def phandle(node):
        handle = tree[node]["phandle"]
        if len(handle) != 4 or handle in (bytes(4), b"\xff" * 4):
            raise ValueError(f"Invalid phandle at {node}")
        return handle

    return {
        WRAPPER: {"qcom,select-utmi-as-pipe-clk": None,
                  "assigned-clocks": phandle(GCC) + pack(">I", GCC_USB30_PRIM_MOCK_UTMI_CLK),
                  "assigned-clock-rates": pack(">I", 19_200_000)},
        DWC3: {"assigned-clocks": phandle(GCC) + pack(">I", GCC_USB30_PRIM_MASTER_CLK),
               "assigned-clock-rates": pack(">I", 200_000_000),
               "dr_mode": b"peripheral\0", "usb-role-switch": None,
               "role-switch-default-mode": None, "maximum-speed": b"super-speed\0",
               "snps,dis_u3_susphy_quirk": b"", "snps,dis-u1-entry-quirk": b"",
               "snps,dis-u2-entry-quirk": b"",
               "phys": phandle(HS_PHY) + phandle(PHY) + bytes(4),
               "phy-names": b"usb2-phy\0usb3-phy\0"},
        PHY: {"status": b"okay\0", "orientation-switch": b"",
              "vdda-phy-supply": phandle(L1), "vdda-pll-supply": phandle(L6)},
        DWC3_SS: {"remote-endpoint": phandle(PHY_IN)},
        PHY_IN: {"remote-endpoint": phandle(DWC3_SS)},
        PHY_OUT: {"remote-endpoint": phandle(CONNECTOR)},
        PORT: {"reg": pack(">I", 1)},
        CONNECTOR: {"remote-endpoint": phandle(PHY_OUT)},
    }


def check_usb(tree):
    require_lemonade(tree)
    for node, settings in usb_properties(tree).items():
        for key, value in settings.items():
            if tree[node].get(key) != value:
                raise ValueError(f"Wrong USB property {node}/{key}")


def reservations(blob):
    start = unpack_from(">I", blob, 16)[0]
    for end in range(start, len(blob) - 15, 16):
        if blob[end:end + 16] == bytes(16):
            return blob[start:end]
    raise ValueError("Unterminated FDT reservation list")


def validate_board(base_blob, candidate_blob):
    base = dt_properties(base_blob)
    candidate = dt_properties(candidate_blob)
    require_lemonade(base)
    check_usb(candidate)
    if base[DWC3].get("maximum-speed") != b"high-speed\0" or base[DWC3].get("dr_mode") != b"peripheral\0":
        raise ValueError("Expected the high-speed, peripheral A-slot baseline")
    gcc = base[GCC]["phandle"]
    old_clocks = gcc + pack(">I", GCC_USB30_PRIM_MOCK_UTMI_CLK) + gcc + pack(">I", GCC_USB30_PRIM_MASTER_CLK)
    if (base[WRAPPER].get("assigned-clocks") != old_clocks or
            base[WRAPPER].get("assigned-clock-rates") != pack(">II", 19_200_000, 200_000_000) or
            "assigned-clocks" in base[DWC3] or "assigned-clock-rates" in base[DWC3]):
        raise ValueError("Unexpected initial USB clock assignments")
    if set(candidate) != set(base) | {PORT, CONNECTOR} or PORT in base:
        raise ValueError("Unexpected change in device tree nodes")
    if reservations(base_blob) != reservations(candidate_blob) or base_blob[28:32] != candidate_blob[28:32]:
        raise ValueError("FDT memory reservations or boot CPU changed")

    # Start with the complete device tree read from the slot. Apply exactly
    # the allowed USB deltas and compare every property, including Wi-Fi rails.
    expected = {node: dict(props) for node, props in base.items()}
    expected[PORT], expected[CONNECTOR] = {}, {}
    for node, settings in usb_properties(candidate).items():
        for key, value in settings.items():
            if value is None:
                expected[node].pop(key, None)
            else:
                expected[node][key] = value
    for node in (PHY, L1, L6, HS_PHY, DWC3_SS, PHY_IN, PHY_OUT, CONNECTOR):
        expected[node].setdefault("phandle", candidate[node]["phandle"])
    if expected != candidate:
        changed = [node for node in expected if expected[node] != candidate[node]]
        raise ValueError(f"Unexpected properties in A-slot DTB: {', '.join(changed[:12])}")


def patch_gadget(compressed):
    original = gzip.decompress(compressed)
    offset = 0
    replacement = None
    trailer = False
    while offset < len(original):
        header = original[offset:offset + 110]
        if header[:6] != b"070701":
            raise ValueError("Expected a newc CPIO archive.")
        size = int(header[54:62], 16)
        name_length = int(header[94:102], 16)
        name_start = offset + 110
        name = original[name_start:name_start + name_length - 1]
        data_start = aligned(name_start + name_length, 4)
        data_end = data_start + size
        next_record = aligned(data_end, 4)
        if next_record > len(original):
            raise ValueError("CPIO entry overruns the archive.")
        if name == b"TRAILER!!!":
            if any(original[next_record:]):
                raise ValueError("Unexpected appended CPIO payload.")
            trailer = True
            break
        if name == EARLY_GADGET:
            contents = original[data_start:data_end]
            if replacement is not None or contents.count(OLD_SPEED) != 1:
                raise ValueError("The early gadget script does not match the known speed setting.")
            patched = contents.replace(OLD_SPEED, NEW_SPEED)
            changed_header = header[:54] + f"{len(patched):08x}".encode() + header[62:]
            entry = changed_header + original[name_start:data_start] + patched
            replacement = (offset, next_record, entry.ljust(aligned(len(entry), 4), b"\0"))
        offset = next_record
    if replacement is None or not trailer:
        raise ValueError("The early gadget script or CPIO trailer is missing.")
    start, end, entry = replacement
    return gzip.compress(original[:start] + entry + original[end:], compresslevel=6, mtime=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("kernel_gzip", type=Path)
    parser.add_argument("candidate_dtb", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-dtb", required=True, type=Path,
                        help="Reference DTB compiled from the modified kernel source")
    args = parser.parse_args()

    page, original_header, old = load_boot(args.original.read_bytes())
    kernel = args.kernel_gzip.read_bytes()
    image = gzip.decompress(kernel)
    if image[56:60] != b"ARM\x64" or b"Linux version 6.7.0 " not in image:
        raise ValueError("Expected a Linux 6.7.0 ARM64 Image.gz.")
    dtb = args.candidate_dtb.read_bytes()
    check_usb(dt_properties(args.source_dtb.read_bytes()))
    validate_board(old[-1], dtb)
    initramfs = patch_gadget(old[1])
    sections = [kernel + dtb, initramfs, old[2], old[3], dtb]
    header = bytearray(original_header)
    for offset, section in zip(SECTION_SIZE_FIELDS, sections):
        header[offset:offset + 4] = pack("<I", len(section))
    header[576:608] = boot_id(sections).ljust(32, b"\0")
    output = bytes(header) + b"".join(section.ljust(aligned(len(section), page), b"\0") for section in sections)
    if len(output) > MAX_BOOT_BYTES:
        raise ValueError("Candidate image does not fit this OP9 boot partition.")
    load_boot(output)
    with args.output.open("xb") as destination:
        destination.write(output)
    print(f"{args.output}: {len(output)} bytes")
    print("SHA-256:", hashlib.sha256(output).hexdigest())


if __name__ == "__main__":
    main()
