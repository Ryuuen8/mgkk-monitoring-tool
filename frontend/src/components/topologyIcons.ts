// Icon artwork and automatic device-type detection for the topology map.

export const STATUS_ICON_COLOR: Record<string, string> = {
  up: "#68d2ad",
  down: "#e2726e",
  unknown: "#93a0ac",
};

export const ICON_BODIES: Record<string, string> = {
  router:
    "<path d='M3 8h14'/><path d='M14 5l3 3-3 3'/>" +
    "<path d='M21 16H7'/><path d='M10 13l-3 3 3 3'/>",
  switch:
    "<rect x='3' y='6' width='18' height='12' rx='2'/>" +
    "<path d='M3 10h18'/>" +
    "<path d='M7 14v2M11 14v2M15 14v2M19 14v2'/>",
  firewall:
    "<rect x='3' y='5' width='18' height='14' rx='1.5'/>" +
    "<path d='M3 9.5h18M3 14.5h18'/>" +
    "<path d='M9 5v4.5M15 5v4.5'/>" +
    "<path d='M6 9.5V14M12 9.5V14M18 9.5V14'/>" +
    "<path d='M9 14.5V19M15 14.5V19'/>",
  server:
    "<rect x='4' y='4' width='16' height='7' rx='1.5'/>" +
    "<rect x='4' y='13' width='16' height='7' rx='1.5'/>" +
    "<circle cx='7.5' cy='7.5' r='.6' fill='{COLOR}' stroke='none'/>" +
    "<circle cx='7.5' cy='16.5' r='.6' fill='{COLOR}' stroke='none'/>" +
    "<path d='M15.5 7.5H17M15.5 16.5H17'/>",
  access_point:
    "<path d='M4.5 10.5a10 10 0 0 1 15 0'/>" +
    "<path d='M8 14a6 6 0 0 1 8 0'/>" +
    "<circle cx='12' cy='18' r='1.2' fill='{COLOR}' stroke='none'/>",
  other:
    "<rect x='3' y='4' width='18' height='12' rx='2'/>" +
    "<path d='M9 20h6M12 16v4'/>",
};

export function deviceIcon(type: string, color: string): string {
  const body = (ICON_BODIES[type] ?? ICON_BODIES.other).replaceAll(
    "{COLOR}",
    color,
  );
  const svg =
    "<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24' " +
    "viewBox='0 0 24 24' fill='none' " +
    `stroke='${color}' stroke-width='1.5' stroke-linecap='round' ` +
    `stroke-linejoin='round'>${body}</svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

export const DEFAULT_ICON = deviceIcon("other", STATUS_ICON_COLOR.unknown);

// Device names are often more accurate than a manually picked role, e.g. a PC
// saved as "access_point". Match whole name tokens (or tokens with a numeric
// suffix such as "PC12" / "sw01") so names like "Bryan" are left alone.
const NAME_TYPE_HINTS: { type: string; pattern: RegExp }[] = [
  {
    type: "other",
    pattern:
      /^(pc|pcs|laptop|laptops|desktop|workstation|notebook|macbook|computer|client)\d*$/,
  },
  { type: "firewall", pattern: /^(fw|firewall|fortigate|pfsense|asa)\d*$/ },
  { type: "switch", pattern: /^(sw|switch|catalyst)\d*$/ },
  { type: "router", pattern: /^(rtr|router|gateway|gw)\d*$/ },
  { type: "server", pattern: /^(srv|server)\d*$/ },
  { type: "access_point", pattern: /^(ap|wap|wifi|wireless|wlan)\d*$/ },
];

export function detectIconType(
  name: string,
  hostname: string | null | undefined,
  deviceType: string,
): string {
  const tokens = `${name} ${hostname ?? ""}`
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
  for (const hint of NAME_TYPE_HINTS) {
    if (tokens.some((token) => hint.pattern.test(token))) return hint.type;
  }
  return deviceType in ICON_BODIES ? deviceType : "other";
}
