type UiGuideProps = {
  canManage: boolean;
  canManageCredentials: boolean;
  onDevices: () => void;
  onAddDevice: () => void;
  onCredentials: () => void;
  onTopology: () => void;
  onDiscovery: () => void;
  onAlerts: () => void;
  onCoverage: () => void;
  onProfiles: () => void;
  onAudit: () => void;
};

function UiGuide({
  canManage,
  canManageCredentials,
  onDevices,
  onAddDevice,
  onCredentials,
  onTopology,
  onDiscovery,
  onAlerts,
  onCoverage,
  onProfiles,
  onAudit,
}: UiGuideProps) {
  return (
    <section className="page-section" aria-labelledby="guide-title">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            HELP <span> / </span> SYSTEM GUIDE
          </p>
          <h1 id="guide-title">How to use MGKK Monitoring</h1>
          <p className="subtitle">
            An end-to-end guide to inventory, monitoring, discovery, topology,
            alerting, and administration.
          </p>
        </div>
      </div>

      <div className="guide-layout">
        <nav className="guide-nav" aria-label="Guide sections">
          <a href="#guide-overview">Overview</a>
          <a href="#guide-devices">Devices</a>
          <a href="#guide-device-form">Add or edit a device</a>
          <a href="#guide-device-detail">Device details</a>
          <a href="#guide-topology">Topology</a>
          <a href="#guide-discovery">Discovery</a>
          <a href="#guide-alerts">Alerts</a>
          <a href="#guide-coverage">Profile coverage</a>
          {canManageCredentials && (
            <>
              <a href="#guide-credentials">Credentials</a>
              <a href="#guide-profiles">Monitoring profiles</a>
              <a href="#guide-audit">Audit log</a>
            </>
          )}
          <a href="#guide-status">Status and troubleshooting</a>
          <a href="#guide-roles">Roles and access</a>
        </nav>

        <div className="guide-content">
          <article className="guide-card" id="guide-overview">
            <p className="guide-step">01 / DASHBOARD</p>
            <h2>Overview</h2>
            <p>
              The Overview tab is the operations dashboard. It shows fleet
              counts for up, down, and devices without data, active alerts,
              current latency, and a fleet-status chart. The device telemetry
              panel renders latency, availability, bandwidth, utilization, CPU,
              memory, and error graphs for whichever device you select, with a
              1 hour to 30 day range control.
            </p>
            <p className="muted">
              An operational API does not guarantee every monitored device is
              reachable. When Prometheus is unavailable, status counts and
              telemetry graphs are hidden while inventory and alert history
              remain usable. Use the Devices, Topology, and Alerts views for
              deeper detail.
            </p>
          </article>

          <article className="guide-card" id="guide-devices">
            <p className="guide-step">02 / INVENTORY</p>
            <h2>Devices list</h2>
            <p>
              Devices is the inventory workspace. The summary tiles show the
              total device count, how many are up and down, and the average
              latency of responding devices. The table groups devices into{" "}
              <strong>Needs attention</strong> (down) and <strong>Up</strong>,
              including devices that have not reported yet.
            </p>
            <ul>
              <li>
                <strong>Search</strong> matches name, IP address, vendor, and
                model.
              </li>
              <li>
                <strong>Status buttons</strong> filter the list to All, Down, or
                Up.
              </li>
              <li>
                <strong>Collector and OS family</strong> narrow the list to
                generic SNMP, MikroTik, Cisco, or a specific operating system.
              </li>
              <li>
                <strong>Latency and packet loss</strong> come from the latest
                check. Packet loss is measured for Ping checks only.
              </li>
              <li>
                <strong>Row details</strong> show the collector, OS family, and
                site. Select a row to open the side panel with status, IP, site,
                platform, collector, monitoring profile, and packet loss.
              </li>
            </ul>
            <p>
              {canManage ? (
                <>
                  From the side panel, operators can <strong>Open</strong> a
                  device, <strong>Edit</strong> its settings, or{" "}
                  <strong>Delete</strong> it after confirmation.
                </>
              ) : (
                <>
                  From the side panel, viewers can <strong>Open</strong> a device
                  and review its read-only detail page.
                </>
              )}{" "}
              The list updates automatically and also receives live status
              events while it is open.
            </p>
            <div className="guide-actions">
              <button className="button" onClick={onDevices}>
                Open devices
              </button>
              {canManage && (
                <button className="button button-primary" onClick={onAddDevice}>
                  Add a device
                </button>
              )}
            </div>
          </article>

          <article className="guide-card" id="guide-device-form">
            <p className="guide-step">03 / DEVICE SETUP</p>
            <h2>Add or edit a device</h2>
            <p>
              Adding or editing a device opens a dialog. A site must exist
              first. The form is grouped by the information you provide:
            </p>
            <ul>
              <li>
                <strong>Identity:</strong> a unique device name, site, optional
                MAC address, vendor, model, OS family, OS version, and serial
                number. The database ID is the stable identity; the management
                IP can change.
              </li>
              <li>
                <strong>Network:</strong> the management IPv4 address that the
                poller contacts.
              </li>
              <li>
                <strong>Role and collector:</strong> choose Router, Switch,
                Firewall, Server, Access point, or Other, then select Generic
                SNMP, MikroTik, or Cisco as the telemetry collector.
              </li>
              <li>
                <strong>Check type:</strong> Ping only, SNMP, RouterOS API
                (MikroTik collector), or RESTCONF (Cisco collector). A
                non-ping check requires a matching credential profile.
              </li>
              <li>
                <strong>Topology:</strong> optionally set a parent device. Parent
                links drive placement and alert inhibition for downstream
                devices.
              </li>
              <li>
                <strong>Monitoring profile:</strong> leave empty for automatic
                detection, or enter a profile name to pin it. Profiles control
                which vendor metrics are collected.
              </li>
              <li>
                <strong>Check settings:</strong> pings per check, check timeout,
                and a Poll this device toggle to pause polling without deleting
                inventory.
              </li>
            </ul>
            <p className="muted">
              The first status appears after the next scheduled check and
              Prometheus scrape. Saving opens the device detail page.
            </p>
          </article>

          <article className="guide-card" id="guide-device-detail">
            <p className="guide-step">04 / DEVICE DETAIL</p>
            <h2>Device details</h2>
            <p>
              The detail page combines the latest reachability state with stored
              facts and historical telemetry. The range selector changes the
              metric tiles: in/out bandwidth, interface utilization, CPU,
              memory, latency, availability, and errors/discards.{" "}
              {canManage ? (
                <>
                  <strong>Edit device</strong> reopens the device form.
                </>
              ) : (
                <>Operators can edit the device; viewers see the same data read-only.</>
              )}
            </p>
            <ul>
              <li>
                <strong>Device facts</strong> lists the collector, vendor/model,
                serial/software, pinned or detected monitoring profile, and check
                settings.
              </li>
              <li>
                <strong>Not collected</strong> shows temperature, fan, power
                supply, and voltage readings that the current profile does not
                provide.
              </li>
              <li>
                <strong>Device bandwidth</strong> aggregates interface throughput
                with current and peak in/out rates and peak port utilization.
              </li>
              <li>
                <strong>Interfaces</strong> can be expanded to show admin/oper
                state, connected neighbour or learned MAC, speed, rates,
                utilization, errors, CRC/FCS errors, and discards. Select an
                interface for its traffic and error charts.
              </li>
              <li>
                <strong>Link-speed override</strong> lets operators set an
                effective speed in Mbps when a virtual or tunnel interface
                reports no reliable value.
              </li>
              <li>
                <strong>Reachability history</strong> charts latency and packet
                loss for 1, 6, or 24 hours.
              </li>
            </ul>
            <p className="muted">
              A <strong>Basic metrics only</strong> banner means no monitoring
              profile matched, so only standard interface counters are
              collected. Use Profile coverage to find the device and pin a
              profile.
            </p>
          </article>

          <article className="guide-card" id="guide-topology">
            <p className="guide-step">05 / TOPOLOGY</p>
            <h2>Topology map</h2>
            <p>
              Topology draws discovered devices and links from neighbour,
              interface, and MAC data. It refreshes periodically and is
              colour-coded by current status. Select a device node to open its
              detail page.
            </p>
            <ul>
              <li>
                <strong>Node colour:</strong> up, down, or unknown based on the
                latest check.
              </li>
              <li>
                <strong>Link colour and width:</strong> green below 50%
                utilization, amber from 50–80%, red at 80% or above, and grey
                when utilization is unavailable.
              </li>
              <li>
                <strong>Dashed links</strong> were not seen in the last
                collection cycle.
              </li>
              <li>
                <strong>Dashed boxes</strong> are unresolved neighbours: a link
                points at an address that is not yet in inventory.
              </li>
            </ul>
            <p className="muted">
              If Prometheus is unreachable, the stored map is still shown but
              status colours and utilization are hidden until it recovers.
            </p>
            <div className="guide-actions">
              <button className="button" onClick={onTopology}>
                Open topology
              </button>
            </div>
          </article>

          <article className="guide-card" id="guide-discovery">
            <p className="guide-step">06 / DISCOVERY</p>
            <h2>Discovery queue</h2>
            <p>
              Discovery finds devices with rate-limited ping sweeps and SNMP
              identity probes. Nothing is monitored until an operator approves
              it. The header summarizes targets, pending candidates, candidates
              needing a profile, duplicates, and active scans.
            </p>
            <ul>
              <li>
                <strong>Scan targets</strong> define a site, IPv4 CIDR, scan
                interval, ping and SNMP rate limits, and the SNMP credential
                profiles to try in order.{" "}
                {canManageCredentials
                  ? "Admins can add, enable, disable, and remove targets."
                  : "Admins manage scan targets."}
              </li>
              <li>
                <strong>Scan now</strong> queues an immediate run. Operators can
                cancel queued or running scans.
              </li>
              <li>
                <strong>Review queue</strong> lists candidates by state (pending,
                needs profile, approved, ignored, duplicate) and supports search
                by IP, sysName, or MAC. Approving creates a monitored device and
                applies the detected profile; ignoring keeps the candidate for
                reference.
              </li>
              <li>
                <strong>Recent scans</strong> reports hosts responsive, SNMP
                hosts, candidates created, who requested the run, and any error.
              </li>
            </ul>
            <div className="guide-actions">
              <button className="button" onClick={onDiscovery}>
                Open discovery
              </button>
            </div>
          </article>

          <article className="guide-card" id="guide-alerts">
            <p className="guide-step">07 / ALERTING</p>
            <h2>Alert center</h2>
            <p>
              The Alert center combines live alert state, history, planned
              maintenance, silences, and syslog. Prometheus evaluates the rules
              and Alertmanager forwards events; the UI shows the result and
              updates when new events arrive.
            </p>
            <ul>
              <li>
                <strong>Active</strong> lists firing alerts with severity,
                device, site, start time, duration, and state. Select the device
                name or Open to jump to its detail page.
              </li>
              <li>
                <strong>History</strong> lists resolved alerts using the same
                filters.
              </li>
              <li>
                <strong>Maintenance</strong> creates a window for a device,
                group, or site with start and end times. When notification
                suppression is enabled, matching Alertmanager silences are
                created; the window remains authoritative for in-app
                suppression. Deleting a window releases its silences.
              </li>
              <li>
                <strong>Silences</strong> mutes a specific alert. Use Silence on
                a firing alert, choose a duration (1–72 hours), and add an
                optional comment. End a silence early from the same tab.
              </li>
              <li>
                <strong>Syslog</strong> shows recent events received on UDP/TCP
                5514, matched to devices by management IP.
              </li>
            </ul>
            <p className="muted">
              Viewers can read every tab. Operators can acknowledge, silence,
              and manage maintenance windows.
            </p>
            <div className="guide-actions">
              <button className="button" onClick={onAlerts}>
                Open alerts
              </button>
            </div>
          </article>

          <article className="guide-card" id="guide-coverage">
            <p className="guide-step">08 / COVERAGE</p>
            <h2>Profile coverage</h2>
            <p>
              Profile coverage shows how well monitoring profiles match the
              inventory. The header counts matched devices, unassigned devices,
              and devices collecting basic metrics only.
            </p>
            <ul>
              <li>
                <strong>Profiles</strong> lists each profile, whether it is
                shipped or unknown, and the devices using it.
              </li>
              <li>
                <strong>Needs a profile</strong> flags devices where automatic
                detection failed or the profile is pinned but only basic metrics
                are collected.
              </li>
              <li>
                <strong>Unassigned</strong> lists devices with no profile or
                basic metrics only. Select a device to open it and pin a profile
                from the device form.
              </li>
            </ul>
            <div className="guide-actions">
              <button className="button" onClick={onCoverage}>
                Open coverage
              </button>
            </div>
          </article>

          {canManageCredentials && (
            <article className="guide-card" id="guide-credentials">
              <p className="guide-step">09 / ACCESS PROFILES</p>
              <h2>Credential profiles</h2>
              <p>
                Credential profiles are shared authentication records for
                monitored devices. Supported types are SNMP v2c, SNMP v3,
                RouterOS API, Cisco RESTCONF, Cisco SSH, and read-only SSH. A
                device check uses a matching profile type.
              </p>
              <ul>
                <li>
                  <strong>SNMP v2c</strong> stores a read-only community string on
                  the configured port.
                </li>
                <li>
                  <strong>SNMP v3</strong> stores a security username, SHA-1 or
                  SHA-256 authentication, and AES-128 privacy.
                </li>
                <li>
                  <strong>RouterOS API and Cisco RESTCONF</strong> store a
                  read-only username and password, a port, and a TLS certificate
                  verification toggle. Keep verification enabled outside a lab.
                </li>
                <li>
                  <strong>Cisco SSH and SSH</strong> store a read-only account
                  for management access.
                </li>
              </ul>
              <p>
                Secrets are encrypted before storage and never returned by the
                API. To replace a secret, edit the profile and enter a new value;
                leave it blank to keep the current one. A profile assigned to a
                device cannot be deleted. The backend requires{" "}
                <code>ENCRYPTION_KEY</code>; keep it private and unchanged while
                secrets are in use.
              </p>
              <div className="guide-actions">
                <button className="button button-primary" onClick={onCredentials}>
                  Open credentials
                </button>
              </div>
            </article>
          )}

          {canManageCredentials && (
            <article className="guide-card" id="guide-profiles">
              <p className="guide-step">10 / MONITORING PROFILES</p>
              <h2>Monitoring profile files</h2>
              <p>
                Profiles is the admin editor for the YAML profile files mounted
                into the API and poller. Profiles decide which vendor metrics and
                collectors run for a device. They never contain secrets.
              </p>
              <ul>
                <li>
                  Select a file to edit it, or add a new file from a starting
                  template.
                </li>
                <li>
                  <strong>Save and validate</strong> checks the entire profile
                  set before writing. Invalid changes are rejected without
                  altering the file.
                </li>
                <li>
                  The API reloads immediately after a successful save; workers
                  pick up the change on their next tick.
                </li>
                <li>
                  The baseline <code>generic-snmp</code> profile cannot be
                  deleted.
                </li>
              </ul>
              <div className="guide-actions">
                <button className="button button-primary" onClick={onProfiles}>
                  Open monitoring profiles
                </button>
              </div>
            </article>
          )}

          {canManageCredentials && (
            <article className="guide-card" id="guide-audit">
              <p className="guide-step">11 / ADMINISTRATION</p>
              <h2>Audit log</h2>
              <p>
                The Audit log is an append-only record of inventory, credential,
                profile, alert, maintenance, and silence changes. Each row shows
                when the change happened, the actor and role, the action, the
                target, and a summary.
              </p>
              <p>
                Filter by actor username or action (for example{" "}
                <code>device.create</code>) and page through the results. Secret,
                password, token, community, credential, and key values are
                filtered out before storage.
              </p>
              <div className="guide-actions">
                <button className="button" onClick={onAudit}>
                  Open audit log
                </button>
              </div>
            </article>
          )}

          <article className="guide-card" id="guide-status">
            <p className="guide-step">12 / TROUBLESHOOTING</p>
            <h2>Understanding status</h2>
            <ul>
              <li>
                <strong>No data:</strong> the poller has not produced a sample
                yet, or Prometheus has not scraped it. Allow a poll interval and
                scrape cycle.
              </li>
              <li>
                <strong>Down:</strong> the selected check failed. Confirm the
                address, routing, firewall rules, service settings, and
                credentials.
              </li>
              <li>
                <strong>SNMP:</strong> ensure the selected v2c community or v3
                user is enabled and reachable over UDP on the profile port from
                the poller container.
              </li>
              <li>
                <strong>RouterOS:</strong> enable <code>www-ssl</code> for REST,
                or allow API-SSL on port 8729 as the v6 fallback. Use a read-only
                account and permit HTTPS from the poller network.
              </li>
              <li>
                <strong>Cisco RESTCONF:</strong> enable the RESTCONF service,
                allow HTTPS, and assign a Cisco RESTCONF profile.
              </li>
              <li>
                <strong>Ping:</strong> the poller container needs ICMP access
                (<code>NET_RAW</code> or permitted unprivileged ping). Docker
                Desktop may need extra routing to reach a separate lab subnet.
              </li>
              <li>
                <strong>Missing charts or topology colours:</strong> check the
                Prometheus warning banners. Inventory and stored topology still
                load, but live series are hidden.
              </li>
              <li>
                <strong>Basic metrics only:</strong> open Profile coverage, then
                pin a matching monitoring profile on the device.
              </li>
            </ul>
          </article>

          <article className="guide-card" id="guide-roles">
            <p className="guide-step">13 / ACCESS</p>
            <h2>Roles and access</h2>
            <p>
              Accounts sign in through Keycloak. Your group membership determines
              the role shown in the top bar. Every API route and the live event
              WebSocket require a valid token.
            </p>
            <ul>
              <li>
                <strong>Viewer:</strong> read-only access to Overview, Devices,
                device details, Topology, Discovery, Alerts, Profile coverage,
                and this guide.
              </li>
              <li>
                <strong>Operator:</strong> everything a viewer can do, plus add
                and edit devices, open and run discovery scans, approve or ignore
                candidates, acknowledge and silence alerts, and manage
                maintenance windows and interface speed overrides.
              </li>
              <li>
                <strong>Admin:</strong> everything an operator can do, plus
                credential profiles, discovery scan targets, monitoring profile
                files, and the audit log.
              </li>
            </ul>
            <p className="muted">
              For the platform architecture and a presentation talk track, see
              the system flow documentation in the project README.
            </p>
          </article>
        </div>
      </div>
    </section>
  );
}

export default UiGuide;
