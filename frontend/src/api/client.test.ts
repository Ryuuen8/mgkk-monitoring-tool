import { describe, expect, it } from "vitest";
import {
  autoBandwidthInterface,
  changedDeviceFields,
  errorMessage,
  formatCollector,
  formatLatency,
  formatLoss,
  formatMbps,
  formatOsFamily,
  formatPercent,
  peakUtilization,
  showsPacketLoss,
} from "./client";

describe("formatOsFamily", () => {
  it("maps vendor OS families", () => {
    expect(formatOsFamily("routeros")).toBe("RouterOS");
    expect(formatOsFamily("iosxe")).toBe("Cisco IOS-XE");
    expect(formatOsFamily("nxos")).toBe("Cisco NX-OS");
    expect(formatOsFamily("linux")).toBe("Linux");
    expect(formatOsFamily("other")).toBe("Other");
  });

  it("handles a missing family", () => {
    expect(formatOsFamily(null)).toBe("Not recorded");
    expect(formatOsFamily(undefined)).toBe("Not recorded");
  });
});

describe("formatLatency", () => {
  it("formats milliseconds to one decimal", () => {
    expect(formatLatency(12.345)).toBe("12.3 ms");
    expect(formatLatency(0)).toBe("0.0 ms");
  });

  it("shows a dash when latency is unknown", () => {
    expect(formatLatency(null)).toBe("—");
    expect(formatLatency(undefined)).toBe("—");
  });
});

describe("formatLoss", () => {
  it("formats a fraction as a percentage", () => {
    expect(formatLoss(0)).toBe("0%");
    expect(formatLoss(0.25)).toBe("25%");
  });

  it("shows a dash when loss is unknown", () => {
    expect(formatLoss(null)).toBe("—");
  });
});

describe("showsPacketLoss", () => {
  it("is true only for ICMP ping checks", () => {
    expect(showsPacketLoss("ping_only")).toBe(true);
    expect(showsPacketLoss("snmp")).toBe(false);
    expect(showsPacketLoss("routeros_api")).toBe(false);
    expect(showsPacketLoss("restconf")).toBe(false);
  });

  it("is false when the check type is missing", () => {
    expect(showsPacketLoss(null)).toBe(false);
    expect(showsPacketLoss(undefined)).toBe(false);
  });
});

describe("autoBandwidthInterface", () => {
  const interfaces = [
    {
      id: 1,
      name: "loopback_0",
      description: "Loopback Pseudo-Interface 1",
      oper_status: 1,
    },
    { id: 58, name: "wireless_32780", description: "Wi-Fi 5", oper_status: 6 },
    {
      id: 21,
      name: "ethernet_32774",
      description: "VMware Network Adapter VMnet8",
      oper_status: 1,
    },
    { id: 38, name: "wireless_32800", description: "Wi-Fi 13", oper_status: 1 },
  ];

  it("picks the Up interface carrying traffic", () => {
    const traffic = new Map([
      [1, 0],
      [21, 0],
      [38, 306_619],
    ]);
    expect(autoBandwidthInterface(interfaces, traffic)?.id).toBe(38);
  });

  it("prefers an Up Wi-Fi adapter before traffic data arrives", () => {
    expect(autoBandwidthInterface(interfaces)?.id).toBe(38);
  });

  it("uses the busiest Up non-loopback interface without Wi-Fi", () => {
    const wired = [
      { id: 1, name: "loopback_0", description: null, oper_status: 1 },
      { id: 8, name: "ethernet_0", description: "Ethernet", oper_status: 1 },
      { id: 9, name: "ethernet_1", description: "Ethernet 2", oper_status: 1 },
      { id: 10, name: "ethernet_2", description: "Ethernet 3", oper_status: 2 },
    ];
    const traffic = new Map([
      [8, 500],
      [9, 9_000],
    ]);
    expect(autoBandwidthInterface(wired, traffic)?.id).toBe(9);
  });

  it("falls back to the first interface when nothing is Up", () => {
    expect(
      autoBandwidthInterface([
        { id: 3, name: "wireless_1", description: "Wi-Fi", oper_status: 6 },
        { id: 4, name: "ethernet_1", description: "Ethernet", oper_status: 2 },
      ])?.id,
    ).toBe(3);
  });

  it("returns null when there are no interfaces", () => {
    expect(autoBandwidthInterface([])).toBeNull();
  });
});

describe("changedDeviceFields", () => {
  const body = {
    site_id: "site-1",
    name: "edge",
    ip_address: "192.0.2.10",
    profile: null,
    ping_count: 5,
  };
  const current = {
    site_id: "site-1",
    name: "edge",
    ip_address: "192.0.2.10",
    profile: "cisco-iosxe",
    ping_count: 5,
  };

  it("keeps only fields that differ from the loaded device", () => {
    expect(changedDeviceFields(body, current)).toEqual({ profile: null });
  });

  it("returns an empty patch when nothing changed", () => {
    expect(changedDeviceFields(body, { ...current, profile: null })).toEqual({});
  });
});

describe("formatCollector", () => {
  it("labels the supported collectors", () => {
    expect(formatCollector("generic_snmp")).toBe("Generic SNMP");
    expect(formatCollector("mikrotik")).toBe("MikroTik");
    expect(formatCollector("cisco")).toBe("Cisco");
  });

  it("passes unknown values through", () => {
    expect(formatCollector("snmp")).toBe("snmp");
  });
});

describe("formatMbps", () => {
  it("formats bit rates as Mbps", () => {
    expect(formatMbps(1_500_000)).toBe("1.50 Mbps");
    expect(formatMbps(0)).toBe("0.00 Mbps");
  });

  it("handles missing values", () => {
    expect(formatMbps(null)).toBe("—");
    expect(formatMbps(undefined)).toBe("—");
    expect(formatMbps(Number.NaN)).toBe("—");
  });
});

describe("formatPercent", () => {
  it("defaults to one decimal", () => {
    expect(formatPercent(12.34)).toBe("12.3%");
    expect(formatPercent(0)).toBe("0.0%");
  });

  it("handles missing values", () => {
    expect(formatPercent(null)).toBe("—");
  });
});

describe("peakUtilization", () => {
  it("returns the highest inbound or outbound utilization", () => {
    expect(
      peakUtilization([
        { in_utilization_percent: 12.5, out_utilization_percent: 4 },
        { in_utilization_percent: null, out_utilization_percent: 44.2 },
      ]),
    ).toBe(44.2);
  });

  it("returns null when no interface reports utilization", () => {
    expect(
      peakUtilization([
        { in_utilization_percent: null, out_utilization_percent: null },
      ]),
    ).toBeNull();
    expect(peakUtilization([])).toBeNull();
  });
});

describe("errorMessage", () => {
  it("returns Error messages", () => {
    expect(errorMessage(new Error("boom"))).toBe("boom");
  });

  it("reads a FastAPI string detail", () => {
    expect(errorMessage({ detail: "site not found" })).toBe("site not found");
  });

  it("joins validation details", () => {
    expect(
      errorMessage({
        detail: [{ msg: "field required" }, { msg: "bad type" }],
      }),
    ).toBe("field required; bad type");
  });

  it("falls back for unknown values", () => {
    expect(errorMessage({})).toBe(
      "Request failed. Check that the API is running.",
    );
    expect(errorMessage("nope")).toBe(
      "Request failed. Check that the API is running.",
    );
  });
});
