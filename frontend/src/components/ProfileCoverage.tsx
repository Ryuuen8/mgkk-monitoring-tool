import { useQuery } from "@tanstack/react-query";
import {
  api,
  errorMessage,
  type ProfileCoverage as ProfileCoverageData,
} from "../api/client";

type Props = {
  onOpenDevice: (id: string) => void;
};

function ProfileCoverage({ onOpenDevice }: Props) {
  const coverageQuery = useQuery<ProfileCoverageData>({
    queryKey: ["v1-profile-coverage"],
    queryFn: async () => {
      const response = await api.GET("/api/v1/profiles/coverage");
      if ("error" in response) throw new Error(errorMessage(response.error));
      return response.data;
    },
    refetchInterval: 60_000,
  });

  if (coverageQuery.isPending) {
    return <section className="page-section muted">Loading profile coverage…</section>;
  }
  if (coverageQuery.error || !coverageQuery.data) {
    return (
      <section className="page-section">
        <p className="banner banner-error">
          Profile coverage unavailable: {errorMessage(coverageQuery.error)}
        </p>
      </section>
    );
  }

  const coverage = coverageQuery.data;
  const covered = coverage.profiles.reduce(
    (total, entry) => total + entry.device_count,
    0,
  );

  return (
    <section className="page-section">
      <div className="intro">
        <p className="eyebrow">
          INVENTORY <span> / </span> PROFILE COVERAGE
        </p>
        <h1>Profiles and basic-metrics devices.</h1>
        <p className="subtitle">
          {covered} device{covered === 1 ? "" : "s"} matched a monitoring
          profile · {coverage.unassigned.length} unassigned ·{" "}
          {coverage.basic_metrics_only.length} basic metrics only
        </p>
      </div>

      <div className="section-heading">
        <h2>Profiles</h2>
        <span className="service-count">
          {coverage.profiles.length.toString().padStart(2, "0")} PROFILES
        </span>
      </div>
      <div className="table-wrap">
        <table className="device-table">
          <thead>
            <tr>
              <th>Profile</th>
              <th>Status</th>
              <th>Devices</th>
            </tr>
          </thead>
          <tbody>
            {coverage.profiles.map((entry) => (
              <tr key={entry.name}>
                <td className="mono">{entry.name}</td>
                <td>{entry.known ? "Shipped" : "Unknown"}</td>
                <td>
                  {entry.devices.length === 0
                    ? "No devices"
                    : entry.devices.map((device) => (
                        <button
                          className="link-button"
                          key={device.device_id}
                          onClick={() => onOpenDevice(device.device_id)}
                        >
                          {device.name} ({device.site_code})
                        </button>
                      ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="section-heading">
        <h2>Needs a profile</h2>
        <span className="service-count">
          {coverage.basic_metrics_only.length.toString().padStart(2, "0")} FLAGGED
        </span>
      </div>
      {coverage.basic_metrics_only.length === 0 ? (
        <p className="muted">
          Every device collected more than the basic interface counters.
        </p>
      ) : (
        <div className="table-wrap">
          <table className="device-table">
            <thead>
              <tr>
                <th>Device</th>
                <th>Site</th>
                <th>Profile</th>
              </tr>
            </thead>
            <tbody>
              {coverage.basic_metrics_only.map((device) => (
                <tr key={device.device_id}>
                  <td>
                    <button
                      className="link-button device-name"
                      onClick={() => onOpenDevice(device.device_id)}
                    >
                      {device.name}
                    </button>
                  </td>
                  <td>{device.site_code}</td>
                  <td>
                    {device.profile_pinned ? "Pinned" : "Auto-detect failed"} —
                    basic metrics only
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="section-heading">
        <h2>Unassigned</h2>
        <span className="service-count">
          {coverage.unassigned.length.toString().padStart(2, "0")} DEVICES
        </span>
      </div>
      {coverage.unassigned.length === 0 ? (
        <p className="muted">No unassigned devices.</p>
      ) : (
        <div className="table-wrap">
          <table className="device-table">
            <thead>
              <tr>
                <th>Device</th>
                <th>Site</th>
                <th>Profile</th>
              </tr>
            </thead>
            <tbody>
              {coverage.unassigned.map((device) => (
                <tr key={device.device_id}>
                  <td>
                    <button
                      className="link-button device-name"
                      onClick={() => onOpenDevice(device.device_id)}
                    >
                      {device.name}
                    </button>
                  </td>
                  <td>{device.site_code}</td>
                  <td>{device.basic_metrics_only ? "Basic metrics only" : "None"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default ProfileCoverage;
