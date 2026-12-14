import type { VerifiedLaptopSummary } from "../types/assistant";
import {
  formatAvailability,
  formatLkr,
  formatTimestamp,
  formatVerificationBadge,
  getSafeExternalHref,
} from "../utils/formatters";

interface RecommendationCardsProps {
  recommendations: VerifiedLaptopSummary[];
  hasSearched: boolean;
  selectedCompareIds: string[];
  onToggleCompare: (configId: string) => void;
}

export function RecommendationCards({
  recommendations,
  hasSearched,
  selectedCompareIds,
  onToggleCompare,
}: RecommendationCardsProps) {
  if (!hasSearched) {
    return null;
  }

  if (recommendations.length === 0) {
    return (
      <section className="panel panel--empty" aria-label="No matching laptops">
        <h3>No verified laptops matched all filters</h3>
        <p>
          RecoSmart enforces SQL hard constraints strictly against verified
          manufacturer specifications and fresh Kapruka offers. Try relaxing
          your budget, RAM, storage, or stock filters.
        </p>
      </section>
    );
  }

  return (
    <section className="panel" aria-label="Verified laptop recommendations">
      <div className="panel__header">
        <h3>Verified configurations ({recommendations.length})</h3>
        <span className="panel__hint">
          Select 2–4 laptops to compare side by side
        </span>
      </div>

      <div className="card-grid">
        {recommendations.map((item) => {
          const badge = formatVerificationBadge(item.verification_status);
          const specs = item.verified_specs ?? {};
          const primaryOffer = item.offers[0] ?? null;
          const availability = primaryOffer
            ? formatAvailability(primaryOffer.availability_status)
            : null;
          const isSelected = selectedCompareIds.includes(item.configuration_id);

          return (
            <article key={item.configuration_id} className="laptop-card">
              <div className="laptop-card__top">
                <div>
                  <span className={`badge badge--${badge.tone}`}>
                    {badge.label}
                  </span>
                  <h4 className="laptop-card__title">{item.canonical_name}</h4>
                  <p className="laptop-card__sku">
                    {item.manufacturer} · {item.family} ·{" "}
                    {item.identifier_type.toUpperCase()}: {item.manufacturer_sku}
                  </p>
                </div>
                <label className="compare-toggle">
                  <input
                    type="checkbox"
                    checked={isSelected}
                    onChange={() => onToggleCompare(item.configuration_id)}
                  />
                  <span>Compare</span>
                </label>
              </div>

              {item.verification_status === "partial" && (
                <p className="laptop-card__caveat">
                  Partial platform evidence: only verified fields are shown.
                </p>
              )}

              <dl className="spec-list">
                <div>
                  <dt>Processor</dt>
                  <dd>
                    {specs.cpu_model
                      ? String(specs.cpu_model)
                      : specs.cpu_brand
                        ? String(specs.cpu_brand)
                        : "Unverified / N/A"}
                  </dd>
                </div>
                <div>
                  <dt>RAM</dt>
                  <dd>
                    {specs.ram_gb != null ? `${specs.ram_gb} GB` : "Unverified / N/A"}
                  </dd>
                </div>
                <div>
                  <dt>Storage</dt>
                  <dd>
                    {specs.storage_gb != null
                      ? `${specs.storage_gb} GB`
                      : "Unverified / N/A"}
                  </dd>
                </div>
                <div>
                  <dt>Graphics</dt>
                  <dd>
                    {specs.gpu_model
                      ? String(specs.gpu_model)
                      : specs.gpu_type
                        ? String(specs.gpu_type)
                        : "Not specified"}
                  </dd>
                </div>
                <div>
                  <dt>Display</dt>
                  <dd>
                    {specs.display_size_in != null
                      ? `${specs.display_size_in}" ${specs.display_resolution ?? ""}`.trim()
                      : "Unverified / N/A"}
                  </dd>
                </div>
              </dl>

              <div className="offer-box">
                {primaryOffer ? (
                  <>
                    <div className="offer-box__row">
                      <span className="offer-box__price">
                        {formatLkr(primaryOffer.price_amount)}
                      </span>
                      {availability && (
                        <span className={`badge badge--${availability.tone}`}>
                          {availability.label}
                        </span>
                      )}
                    </div>
                    <p className="offer-box__meta">
                      Retailer: {primaryOffer.retailer_name}
                      {!primaryOffer.is_stale
                        ? ` · Recently checked (${formatTimestamp(primaryOffer.observed_at)})`
                        : primaryOffer.freshness_tier === "older_historical"
                          ? ` · Older historical record (checked ${formatTimestamp(primaryOffer.observed_at)}) — not current`
                          : ` · Historical price (checked ${formatTimestamp(primaryOffer.observed_at)}) — not current`}
                    </p>
                    {item.price_note && (
                      <p className="offer-box__meta">{item.price_note}</p>
                    )}
                    {(() => {
                      const safeOfferUrl = getSafeExternalHref(primaryOffer.product_url);
                      return safeOfferUrl ? (
                        <a
                          className="ext-link"
                          href={safeOfferUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          View retailer listing ↗
                        </a>
                      ) : (
                        <span className="offer-box__meta">
                          Retailer link unavailable
                        </span>
                      );
                    })()}
                  </>
                ) : (
                  <p className="offer-box__empty">
                    {item.price_note || "No verified Kapruka offer linked."}
                  </p>
                )}
              </div>

              {item.source_citations.length > 0 && (
                <div className="card-sources">
                  <span className="card-sources__label">Manufacturer source:</span>
                  {item.source_citations.map((cit, idx) => {
                    const safeUrl = getSafeExternalHref(cit.url);
                    return safeUrl ? (
                      <a
                        key={`${safeUrl}-${idx}`}
                        className="ext-link"
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {cit.title || safeUrl} ↗
                      </a>
                    ) : (
                      <span key={idx} className="card-sources__label">
                        {cit.title || "Official source"} (link unavailable)
                      </span>
                    );
                  })}
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
