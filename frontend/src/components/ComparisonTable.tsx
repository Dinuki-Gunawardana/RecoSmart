import type {
  LaptopComparisonPayload,
  VerifiedLaptopSummary,
} from "../types/assistant";
import { formatAvailability, formatLkr, formatTimestamp } from "../utils/formatters";

interface ComparisonTableProps {
  comparison: LaptopComparisonPayload | null;
  recommendations: VerifiedLaptopSummary[];
  selectedCompareIds: string[];
}

export function ComparisonTable({
  comparison,
  recommendations,
  selectedCompareIds,
}: ComparisonTableProps) {
  const selectedConfigs = recommendations.filter((r) =>
    selectedCompareIds.includes(r.configuration_id),
  );
  const items: VerifiedLaptopSummary[] =
    comparison && comparison.configurations.length >= 2
      ? comparison.configurations
      : selectedConfigs.length >= 2
        ? selectedConfigs
        : [];

  if (items.length < 2) {
    return null;
  }

  const highlights = comparison?.highlights ?? {};
  const caveats =
    comparison?.partial_verification_caveats ??
    items
      .filter((it) => it.verification_status === "partial")
      .map((it) => it.canonical_name);

  return (
    <section className="panel" aria-label="Laptop comparison">
      <div className="panel__header">
        <h3>Side-by-side comparison ({items.length})</h3>
        {Object.keys(highlights).length > 0 && (
          <div className="highlights">
            {Object.entries(highlights).map(([key, value]) => (
              <span key={key} className="highlight-chip">
                {key.replace(/_/g, " ")}: <strong>{value}</strong>
              </span>
            ))}
          </div>
        )}
      </div>

      {caveats.length > 0 && (
        <p className="panel__caveat">
          Partial verification caveat applies to: {caveats.join(", ")}.
        </p>
      )}

      <div className="table-scroll">
        <table className="compare-table">
          <thead>
            <tr>
              <th scope="col">Attribute</th>
              {items.map((it) => (
                <th key={it.configuration_id} scope="col">
                  <div>{it.canonical_name}</div>
                  <div className="compare-table__sub">
                    {it.identifier_type.toUpperCase()}: {it.manufacturer_sku}
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">Verification</th>
              {items.map((it) => (
                <td key={it.configuration_id}>{it.verification_status}</td>
              ))}
            </tr>
            <tr>
              <th scope="row">Processor</th>
              {items.map((it) => (
                <td key={it.configuration_id}>
                  {String(
                    it.verified_specs?.cpu_model ??
                      it.verified_specs?.cpu_brand ??
                      "Unverified / N/A",
                  )}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">RAM</th>
              {items.map((it) => (
                <td key={it.configuration_id}>
                  {it.verified_specs?.ram_gb != null
                    ? `${it.verified_specs.ram_gb} GB`
                    : "Unverified / N/A"}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Storage</th>
              {items.map((it) => (
                <td key={it.configuration_id}>
                  {it.verified_specs?.storage_gb != null
                    ? `${it.verified_specs.storage_gb} GB`
                    : "Unverified / N/A"}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Graphics</th>
              {items.map((it) => (
                <td key={it.configuration_id}>
                  {String(
                    it.verified_specs?.gpu_model ??
                      it.verified_specs?.gpu_type ??
                      "Not specified",
                  )}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Display</th>
              {items.map((it) => (
                <td key={it.configuration_id}>
                  {it.verified_specs?.display_size_in != null
                    ? `${it.verified_specs.display_size_in}" ${it.verified_specs.display_resolution ?? ""}`.trim()
                    : "Unverified / N/A"}
                </td>
              ))}
            </tr>
            <tr>
              <th scope="row">Kapruka price</th>
              {items.map((it) => {
                const offer = it.offers[0];
                return (
                  <td key={it.configuration_id}>
                    {offer
                      ? `${formatLkr(offer.price_amount)} (${
                          offer.is_stale
                            ? `Historical: ${formatTimestamp(offer.observed_at)}`
                            : "Recently checked"
                        })`
                      : it.price_note || "No linked offer"}
                  </td>
                );
              })}
            </tr>
            <tr>
              <th scope="row">Availability</th>
              {items.map((it) => {
                const offer = it.offers[0];
                return (
                  <td key={it.configuration_id}>
                    {offer
                      ? formatAvailability(offer.availability_status).label
                      : "Unknown"}
                  </td>
                );
              })}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
