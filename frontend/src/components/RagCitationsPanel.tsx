import type { RagCitationMetadata } from "../types/assistant";
import { getSafeExternalHref } from "../utils/formatters";

interface RagCitationsPanelProps {
  citations: RagCitationMetadata[];
  hasSearched: boolean;
}

export function RagCitationsPanel({
  citations,
  hasSearched,
}: RagCitationsPanelProps) {
  if (!hasSearched) {
    return null;
  }

  return (
    <section className="panel" aria-label="RAG source citations">
      <div className="panel__header">
        <h3>Retrieved RAG evidence ({citations.length})</h3>
      </div>

      {citations.length === 0 ? (
        <p className="panel__empty-text">
          No RAG knowledge citations were retrieved for this response.
        </p>
      ) : (
        <ul className="citation-list">
          {citations.map((cit, index) => {
            const safeUrl = getSafeExternalHref(cit.source_url);
            return (
              <li
                key={`${cit.configuration_id ?? "cit"}-${index}`}
                className="citation-item"
              >
                <div>
                  <strong>{cit.canonical_name || "Curated configuration"}</strong>
                  {cit.verification_status && (
                    <span className="citation-item__status">
                      {" "}
                      ({cit.verification_status})
                    </span>
                  )}
                  {cit.source_title && (
                    <div className="citation-item__title">{cit.source_title}</div>
                  )}
                </div>
                {safeUrl ? (
                  <a
                    className="ext-link"
                    href={safeUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Official source ↗
                  </a>
                ) : (
                  <span className="citation-item__status">Source link unavailable</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
