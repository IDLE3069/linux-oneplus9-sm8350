#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Apply the same board fragment to a boot image that has its own board fixes.
set -eu
if [ "$#" != 5 ]; then
    echo "Usage: $0 DTC KERNEL_SOURCE USB3_DTSI ACTIVE_DTB OUTPUT_DTB" >&2
    exit 2
fi
dtc=$1
source_tree=$2
fragment=$3
active=$4
result=$5
work_dts=$(mktemp)
trap 'rm -f "$work_dts"' EXIT
"$dtc" -q -I dtb -O dts -o "$work_dts" "$active"
# The packed DTB has phandles but no source labels. Reattach only the labels
# used by the board fragment. Keep every explicit phandle in the input tree.
cat >> "$work_dts" <<'DTS'
gcc: &{/soc@0/clock-controller@100000} {};
usb_1: &{/soc@0/usb@a6f8800} {};
usb_1_dwc3: &{/soc@0/usb@a6f8800/usb@a600000} {};
usb_1_dwc3_ss: &{/soc@0/usb@a6f8800/usb@a600000/ports/port@1/endpoint} {};
usb_1_hsphy: &{/soc@0/phy@88e3000} {};
usb_1_qmpphy: &{/soc@0/phy@88e8000} {};
usb_1_qmpphy_out: &{/soc@0/phy@88e8000/ports/port@0/endpoint} {};
usb_1_qmpphy_usb_ss_in: &{/soc@0/phy@88e8000/ports/port@1/endpoint} {};
pm8350_l1: &{/soc@0/rsc@18200000/regulators-0/ldo1} {};
pm8350_l6: &{/soc@0/rsc@18200000/regulators-0/ldo6} {};
DTS
cpp -P -nostdinc -undef -x assembler-with-cpp -I "$source_tree/include" \
    -include dt-bindings/phy/phy-qcom-qmp.h "$fragment" >> "$work_dts"
"$dtc" -q -I dts -O dtb -o "$result" "$work_dts"
