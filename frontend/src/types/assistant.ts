/** Exact TypeScript contracts matching backend/app/schemas/assistant.py & health.py. */

export type ResponseMode = "llm_tool_calling" | "deterministic_fallback";

export type VerificationStatus =
  | "verified"
  | "partial"
  | "unverified"
  | "conflicting";

export type AvailabilityStatus = "in_stock" | "out_of_stock" | "unknown";

export interface HealthResponse {
  status: "ok" | "degraded";
  app: "running";
  database: "connected" | "unavailable";
  pgvector: "enabled" | "available_not_enabled" | "not_installed" | "unknown";
  detail: string;
}

export interface ProductConstraints {
  max_budget_lkr: number | null;
  min_ram_gb: number | null;
  min_storage_gb: number | null;
  cpu_brand: string | null;
  gpu_type: "integrated" | "dedicated" | null;
  manufacturer: string | null;
  in_stock_only: boolean;
  exclude_stale: boolean;
  compare_requested: boolean;
  use_case_keywords: string[];
}

export interface VerifiedOfferInfo {
  listing_id: string;
  retailer_name: string;
  listing_title: string;
  product_url: string;
  price_amount: number;
  currency: string;
  availability_status: AvailabilityStatus | string;
  observed_at: string;
  age_hours: number;
  is_stale: boolean;
  freshness_tier?: "fresh" | "historical" | "older_historical" | string;
}

export interface SourceCitation {
  title?: string;
  url?: string;
  source_type?: string;
  document_scope?: string;
}

export interface VerifiedLaptopSummary {
  configuration_id: string;
  canonical_name: string;
  manufacturer: string;
  family: string;
  manufacturer_sku: string;
  identifier_type: string;
  verification_status: VerificationStatus | string;
  has_unresolved_conflicts: boolean;
  verified_specs: Record<string, string | number | boolean | null>;
  conflicting_fields: string[];
  source_citations: SourceCitation[];
  offers: VerifiedOfferInfo[];
  lowest_fresh_price_lkr: number | null;
  budget_status?: string;
  price_note?: string | null;
}

export interface LaptopComparisonPayload {
  configurations: VerifiedLaptopSummary[];
  highlights: Record<string, string>;
  partial_verification_caveats: string[];
}

export interface RagCitationMetadata {
  configuration_id?: string;
  canonical_name?: string;
  verification_status?: string;
  is_partial?: boolean;
  source_title?: string | null;
  source_url?: string | null;
  cosine_distance?: number;
  [key: string]: unknown;
}

export interface AssistantRecommendRequest {
  query: string;
  conversation_id?: string | null;
  request_id?: string | null;
  top_k?: number;
  exclude_stale?: boolean;
}

export interface ConversationMessageRequest {
  message: string;
  request_id?: string | null;
  top_k?: number;
  exclude_stale?: boolean;
}

export interface AssistantRecommendResponse {
  conversation_id: string | null;
  response_mode: ResponseMode;
  provider_used: string | null;
  failover_triggered: boolean;
  model_name: string | null;
  needs_clarification: boolean;
  clarification_questions: string[];
  constraints: ProductConstraints;
  answer: string;
  recommendations: VerifiedLaptopSummary[];
  comparison: LaptopComparisonPayload | null;
  rag_citations: RagCitationMetadata[];
  tool_calls_made: string[];
}

export interface ConversationSummary {
  id: string;
  pending_clarification: boolean;
  turn_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationListResponse {
  items: ConversationSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ConversationTurn {
  id: string;
  turn_index: number;
  role: "user" | "assistant";
  content: string;
  response_mode: string | null;
  constraints: Record<string, unknown>;
  recommended_config_ids: string[];
  created_at: string;
}

export interface ConversationDetailResponse {
  id: string;
  active_constraints: Record<string, unknown>;
  last_recommended_config_ids: string[];
  pending_clarification: boolean;
  created_at: string;
  updated_at: string;
  turns: ConversationTurn[];
}

/** UI-level message model combining persisted turn text with rich assistant metadata. */
export interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: string;
  responseMode?: ResponseMode | string | null;
  providerUsed?: string | null;
  failoverTriggered?: boolean;
  modelName?: string | null;
  needsClarification?: boolean;
  clarificationQuestions?: string[];
  constraints?: ProductConstraints;
  recommendations?: VerifiedLaptopSummary[];
  comparison?: LaptopComparisonPayload | null;
  ragCitations?: RagCitationMetadata[];
  toolCallsMade?: string[];
}
