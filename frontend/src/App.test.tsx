import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import type {
  AssistantRecommendResponse,
  ConversationDetailResponse,
  ConversationListResponse,
  ConversationSummary,
  HealthResponse,
  VerifiedLaptopSummary,
} from "./types/assistant";

const SAMPLE_HEALTH: HealthResponse = {
  status: "ok",
  app: "running",
  database: "connected",
  pgvector: "enabled",
  detail: "Application, PostgreSQL, and pgvector are operational.",
};

const SAMPLE_LAPTOP_1: VerifiedLaptopSummary = {
  configuration_id: "11111111-1111-1111-1111-111111111111",
  canonical_name: "Lenovo ThinkPad E14 Gen 5 (i7-1355U / 16GB / 512GB)",
  manufacturer: "Lenovo",
  family: "ThinkPad E14 Gen 5",
  manufacturer_sku: "21JK00GBTH",
  identifier_type: "mtm",
  verification_status: "verified",
  has_unresolved_conflicts: false,
  verified_specs: {
    cpu_brand: "Intel",
    cpu_model: "Core i7-1355U",
    ram_gb: 16,
    storage_gb: 512,
    display_size_in: 14,
    display_resolution: "1920x1200",
    gpu_model: "Intel Iris Xe Graphics",
  },
  conflicting_fields: [],
  source_citations: [
    {
      title: "Lenovo PSREF — ThinkPad E14 Gen 5",
      url: "https://psref.lenovo.com/Detail/ThinkPad/ThinkPad_E14_Gen_5_Intel?M=21JK00GBTH",
    },
  ],
  offers: [
    {
      listing_id: "offer-1",
      retailer_name: "kapruka",
      listing_title: "Lenovo ThinkPad E14 Gen 5",
      product_url: "https://www.kapruka.com/example-thinkpad",
      price_amount: 295000,
      currency: "LKR",
      availability_status: "unknown",
      observed_at: "2026-12-12T09:00:00Z",
      age_hours: 1,
      is_stale: false,
    },
  ],
  lowest_fresh_price_lkr: 295000,
};

const SAMPLE_LAPTOP_2: VerifiedLaptopSummary = {
  configuration_id: "22222222-2222-2222-2222-222222222222",
  canonical_name: "HP ProBook 450 G10 (i7-1355U / 16GB / 512GB)",
  manufacturer: "HP",
  family: "ProBook 450 G10",
  manufacturer_sku: "9Z6Q0PT",
  identifier_type: "sku",
  verification_status: "partial",
  has_unresolved_conflicts: false,
  verified_specs: {
    cpu_brand: "Intel",
    cpu_model: "Core i7-1355U",
    ram_gb: 16,
    storage_gb: 512,
    display_size_in: 15.6,
    display_resolution: "1920x1080",
  },
  conflicting_fields: [],
  source_citations: [
    {
      title: "HP Official Support Specifications",
      url: "https://support.hp.com/us-en/products/laptops",
    },
  ],
  offers: [],
  lowest_fresh_price_lkr: null,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("RecoSmart App", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders initial empty chat, health status, and creates a new conversation", async () => {
    const emptyList: ConversationListResponse = {
      items: [],
      total: 0,
      limit: 30,
      offset: 0,
    };
    const createdConv: ConversationSummary = {
      id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      pending_clarification: false,
      turn_count: 0,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
    };
    let created = false;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) {
        return jsonResponse(SAMPLE_HEALTH);
      }
      if (url.includes("/api/v1/assistant/conversations?") && (!init?.method || init.method === "GET")) {
        return jsonResponse(
          created
            ? { ...emptyList, items: [createdConv], total: 1 }
            : emptyList,
        );
      }
      if (url.endsWith("/api/v1/assistant/conversations") && init?.method === "POST") {
        created = true;
        return jsonResponse(createdConv, 201);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText("API & DB connected")).toBeInTheDocument();
    expect(screen.getByText("Find verified laptops in Sri Lanka")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "+ New conversation" }));
    expect(await screen.findByText("Conversation aaaaaaaa")).toBeInTheDocument();
  });

  it("handles clarification, recommendations, comparison, unknown stock, and RAG citations", async () => {
    const convId = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb";
    const clarifyResponse: AssistantRecommendResponse = {
      conversation_id: convId,
      response_mode: "deterministic_fallback",
      provider_used: "deterministic_fallback",
      failover_triggered: false,
      model_name: null,
      needs_clarification: true,
      clarification_questions: ["What is your maximum budget in LKR?"],
      constraints: {
        max_budget_lkr: null,
        min_ram_gb: null,
        min_storage_gb: null,
        cpu_brand: null,
        gpu_type: null,
        manufacturer: null,
        in_stock_only: false,
        exclude_stale: true,
        compare_requested: false,
        use_case_keywords: [],
      },
      answer: "Could you clarify a few details?",
      recommendations: [],
      comparison: null,
      rag_citations: [],
      tool_calls_made: [],
    };

    const fullResponse: AssistantRecommendResponse = {
      conversation_id: convId,
      response_mode: "deterministic_fallback",
      provider_used: "deterministic_fallback",
      failover_triggered: true,
      model_name: null,
      needs_clarification: false,
      clarification_questions: [],
      constraints: {
        max_budget_lkr: 350000,
        min_ram_gb: 16,
        min_storage_gb: null,
        cpu_brand: "Intel",
        gpu_type: null,
        manufacturer: null,
        in_stock_only: false,
        exclude_stale: true,
        compare_requested: true,
        use_case_keywords: ["programming"],
      },
      answer: "Found 2 eligible configurations matching your constraints.",
      recommendations: [SAMPLE_LAPTOP_1, SAMPLE_LAPTOP_2],
      comparison: {
        configurations: [SAMPLE_LAPTOP_1, SAMPLE_LAPTOP_2],
        highlights: { lowest_fresh_price_lkr: SAMPLE_LAPTOP_1.canonical_name },
        partial_verification_caveats: [SAMPLE_LAPTOP_2.canonical_name],
      },
      rag_citations: [
        {
          configuration_id: SAMPLE_LAPTOP_1.configuration_id,
          canonical_name: SAMPLE_LAPTOP_1.canonical_name,
          verification_status: "verified",
          source_title: "Lenovo PSREF — ThinkPad E14 Gen 5",
          source_url: "https://psref.lenovo.com/Detail/ThinkPad/ThinkPad_E14_Gen_5_Intel?M=21JK00GBTH",
        },
      ],
      tool_calls_made: ["search_verified_laptops", "compare_laptops", "retrieve_product_knowledge"],
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        return jsonResponse(clarifyResponse);
      }
      if (url.endsWith(`/api/v1/assistant/conversations/${convId}/messages`) && init?.method === "POST") {
        return jsonResponse(fullResponse);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const input = await screen.findByLabelText("Ask about laptops, specs, or budget");
    await user.type(input, "Recommend a good laptop{enter}");

    expect(await screen.findByText("What is your maximum budget in LKR?")).toBeInTheDocument();

    await user.type(input, "16GB Intel laptop under LKR 350,000{enter}");

    expect(await screen.findByText("Verified configurations (2)")).toBeInTheDocument();
    expect(
      screen.getAllByText("Deterministic fallback (provider unavailable)").length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Availability unknown").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("No verified Kapruka offer linked.")).toBeInTheDocument();
    expect(screen.getByText("Side-by-side comparison (2)")).toBeInTheDocument();
    expect(screen.getByText("Retrieved RAG evidence (1)")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Official source ↗" })).toHaveAttribute(
      "href",
      "https://psref.lenovo.com/Detail/ThinkPad/ThinkPad_E14_Gen_5_Intel?M=21JK00GBTH",
    );
  });

  it("renders empty recommendation and empty RAG states honestly", async () => {
    const emptySearchRes: AssistantRecommendResponse = {
      conversation_id: "cccccccc-cccc-cccc-cccc-cccccccccccc",
      response_mode: "deterministic_fallback",
      provider_used: "deterministic_fallback",
      failover_triggered: false,
      model_name: null,
      needs_clarification: false,
      clarification_questions: [],
      constraints: {
        max_budget_lkr: 100000,
        min_ram_gb: 32,
        min_storage_gb: null,
        cpu_brand: null,
        gpu_type: null,
        manufacturer: null,
        in_stock_only: false,
        exclude_stale: true,
        compare_requested: false,
        use_case_keywords: [],
      },
      answer: "No verified laptop configurations matched all of your hard constraints.",
      recommendations: [],
      comparison: null,
      rag_citations: [],
      tool_calls_made: ["search_verified_laptops"],
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        return jsonResponse(emptySearchRes);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const input = await screen.findByLabelText("Ask about laptops, specs, or budget");
    await user.type(input, "32GB RAM under LKR 100,000");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByText("No verified laptops matched all filters")).toBeInTheDocument();
    expect(screen.getByText("No RAG knowledge citations were retrieved for this response.")).toBeInTheDocument();
  });

  it("loads conversation history and deletes a conversation after confirmation", async () => {
    const convId = "dddddddd-dddd-dddd-dddd-dddddddddddd";
    const summary: ConversationSummary = {
      id: convId,
      pending_clarification: false,
      turn_count: 2,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:05:00Z",
    };
    const detail: ConversationDetailResponse = {
      id: convId,
      active_constraints: { min_ram_gb: 16 },
      last_recommended_config_ids: [],
      pending_clarification: false,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:05:00Z",
      turns: [
        {
          id: "t1",
          turn_index: 0,
          role: "user",
          content: "Show 16GB laptops",
          response_mode: null,
          constraints: {},
          recommended_config_ids: [],
          created_at: "2026-12-12T10:00:00Z",
        },
        {
          id: "t2",
          turn_index: 1,
          role: "assistant",
          content: "Here are verified 16GB laptops.",
          response_mode: "deterministic_fallback",
          constraints: { min_ram_gb: 16 },
          recommended_config_ids: [],
          created_at: "2026-12-12T10:01:00Z",
        },
      ],
    };

    let deleted = false;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({
          items: deleted ? [] : [summary],
          total: deleted ? 0 : 1,
          limit: 30,
          offset: 0,
        });
      }
      if (url.endsWith(`/api/v1/assistant/conversations/${convId}`) && (!init?.method || init.method === "GET")) {
        return jsonResponse(detail);
      }
      if (url.endsWith(`/api/v1/assistant/conversations/${convId}`) && init?.method === "DELETE") {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const convBtn = await screen.findByRole("button", { name: /Chat dddddddd/i });
    await user.click(convBtn);

    expect(await screen.findByText("Show 16GB laptops")).toBeInTheDocument();
    expect(screen.getByText("Here are verified 16GB laptops.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Delete conversation dddddddd" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /Chat dddddddd/i })).not.toBeInTheDocument();
    });
  });

  it("handles backend unavailable and API errors without losing draft text", async () => {
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) {
        return Promise.reject(new TypeError("Network error"));
      }
      if (url.includes("/api/v1/assistant/conversations?")) {
        return Promise.reject(new TypeError("Network error"));
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        return jsonResponse({ detail: "Recommendation workflow failed." }, 500);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText("Backend offline")).toBeInTheDocument();

    const input = screen.getByLabelText("Ask about laptops, specs, or budget") as HTMLTextAreaElement;
    await user.type(input, "16GB laptop");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Recommendation workflow failed.");
    expect(input.value).toBe("16GB laptop");
  });

  it("opens DeleteConfirmDialog as a modal with showModal, supports Cancel and Escape", async () => {
    const convId = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee";
    const summary: ConversationSummary = {
      id: convId,
      pending_clarification: false,
      turn_count: 0,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
    };

    const showModalSpy = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute("open", "");
    });
    const closeSpy = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute("open");
    });
    const origShowModal = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = showModalSpy;
    HTMLDialogElement.prototype.close = closeSpy;

    try {
      fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
        if (url.includes("/api/v1/assistant/conversations?")) {
          return jsonResponse({ items: [summary], total: 1, limit: 30, offset: 0 });
        }
        return jsonResponse({ detail: "Not found" }, 404);
      });

      const user = userEvent.setup();
      render(<App />);

      await user.click(await screen.findByRole("button", { name: "Delete conversation eeeeeeee" }));
      expect(showModalSpy).toHaveBeenCalledTimes(1);

      const dialog = screen.getByRole("dialog");
      await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
      await waitFor(() => {
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      });

      // Reopen and dismiss via Escape (cancel event on <dialog>)
      await user.click(screen.getByRole("button", { name: "Delete conversation eeeeeeee" }));
      expect(showModalSpy).toHaveBeenCalledTimes(2);
      const reopened = screen.getByRole("dialog");
      fireEvent(reopened, new Event("cancel", { cancelable: true }));
      await waitFor(() => {
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      });
    } finally {
      HTMLDialogElement.prototype.showModal = origShowModal;
      HTMLDialogElement.prototype.close = origClose;
    }
  });

  it("rejects unsafe external URLs and keeps valid HTTPS links clickable with noopener noreferrer", async () => {
    const unsafeLaptop: VerifiedLaptopSummary = {
      ...SAMPLE_LAPTOP_1,
      source_citations: [
        { title: "Bad JS Link", url: "javascript:alert(1)" },
        { title: "Bad HTTP Link", url: "http://example.com/insecure" },
        { title: "Valid HTTPS Spec", url: "https://psref.lenovo.com/Detail/ThinkPad/Valid" },
      ],
      offers: [
        {
          ...SAMPLE_LAPTOP_1.offers[0],
          product_url: "data:text/html,<script>alert(1)</script>",
        },
      ],
    };

    const res: AssistantRecommendResponse = {
      conversation_id: "ffffffff-ffff-ffff-ffff-ffffffffffff",
      response_mode: "deterministic_fallback",
      provider_used: "deterministic_fallback",
      failover_triggered: false,
      model_name: null,
      needs_clarification: false,
      clarification_questions: [],
      constraints: {
        max_budget_lkr: null,
        min_ram_gb: 16,
        min_storage_gb: null,
        cpu_brand: null,
        gpu_type: null,
        manufacturer: null,
        in_stock_only: false,
        exclude_stale: true,
        compare_requested: false,
        use_case_keywords: [],
      },
      answer: "Found 1 laptop.",
      recommendations: [unsafeLaptop],
      comparison: null,
      rag_citations: [
        {
          configuration_id: unsafeLaptop.configuration_id,
          canonical_name: unsafeLaptop.canonical_name,
          source_title: "Bad RAG Link",
          source_url: "vbscript:msgbox(1)",
        },
        {
          configuration_id: unsafeLaptop.configuration_id,
          canonical_name: unsafeLaptop.canonical_name,
          source_title: "Safe RAG Link",
          source_url: "https://psref.lenovo.com/Detail/ThinkPad/RagValid",
        },
      ],
      tool_calls_made: ["search_verified_laptops", "retrieve_product_knowledge"],
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        return jsonResponse(res);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const input = await screen.findByLabelText("Ask about laptops, specs, or budget");
    await user.type(input, "16GB laptop{enter}");

    expect(await screen.findByText("Bad JS Link (link unavailable)")).toBeInTheDocument();
    expect(screen.getByText("Bad HTTP Link (link unavailable)")).toBeInTheDocument();
    expect(screen.getByText("Retailer link unavailable")).toBeInTheDocument();
    expect(screen.getByText("Source link unavailable")).toBeInTheDocument();

    expect(screen.queryByRole("link", { name: /Bad JS Link/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /View retailer listing/i })).not.toBeInTheDocument();

    const validCardLink = screen.getByRole("link", { name: "Valid HTTPS Spec ↗" });
    expect(validCardLink).toHaveAttribute("href", "https://psref.lenovo.com/Detail/ThinkPad/Valid");
    expect(validCardLink).toHaveAttribute("rel", "noopener noreferrer");

    const validRagLink = screen.getByRole("link", { name: "Official source ↗" });
    expect(validRagLink).toHaveAttribute("href", "https://psref.lenovo.com/Detail/ThinkPad/RagValid");
    expect(validRagLink).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("prevents rapid duplicate submissions, reuses request_id on retry, and handles 422 validation errors", async () => {
    let resolvePending: ((r: Response) => void) | null = null;
    const seenRequestIds: string[] = [];
    let attempt = 0;

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        const parsed = JSON.parse(String(init.body));
        seenRequestIds.push(parsed.request_id);
        attempt += 1;
        if (attempt === 1) {
          return await new Promise<Response>((resolve) => {
            resolvePending = resolve;
          });
        }
        return jsonResponse({
          conversation_id: "99999999-9999-9999-9999-999999999999",
          response_mode: "deterministic_fallback",
          provider_used: "deterministic_fallback",
          failover_triggered: false,
          model_name: null,
          needs_clarification: false,
          clarification_questions: [],
          constraints: {
            max_budget_lkr: null,
            min_ram_gb: 16,
            min_storage_gb: null,
            cpu_brand: null,
            gpu_type: null,
            manufacturer: null,
            in_stock_only: false,
            exclude_stale: true,
            compare_requested: false,
            use_case_keywords: [],
          },
          answer: "Retry succeeded.",
          recommendations: [],
          comparison: null,
          rag_citations: [],
          tool_calls_made: ["search_verified_laptops"],
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const input = (await screen.findByLabelText("Ask about laptops, specs, or budget")) as HTMLTextAreaElement;
    await user.type(input, "16GB laptop");
    await user.click(screen.getByRole("button", { name: "Send" }));

    // Rapid duplicate Enter while first request is still pending must not fire a second POST
    fireEvent.keyDown(input, { key: "Enter", shiftKey: false });
    expect(seenRequestIds).toHaveLength(1);

    // Resolve first attempt with HTTP 422 validation error
    resolvePending!(jsonResponse({ detail: "Query validation failed." }, 422));

    expect(await screen.findByRole("alert")).toHaveTextContent("Query validation failed.");
    expect(input.value).toBe("16GB laptop");

    // Retrying the same failed text must reuse the exact same request_id
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Retry succeeded.")).toBeInTheDocument();
    expect(seenRequestIds).toHaveLength(2);
    expect(seenRequestIds[0]).toBeTruthy();
    expect(seenRequestIds[1]).toBe(seenRequestIds[0]);
  });

  it("displays fresh vs historical price labels and unconfirmed budget notes accurately", async () => {
    const freshLaptop: VerifiedLaptopSummary = {
      ...SAMPLE_LAPTOP_1,
      offers: [
        {
          ...SAMPLE_LAPTOP_1.offers[0],
          is_stale: false,
          freshness_tier: "fresh",
        },
      ],
      budget_status: "within_budget",
    };
    const historicalLaptop: VerifiedLaptopSummary = {
      ...SAMPLE_LAPTOP_2,
      offers: [
        {
          listing_id: "offer-hist",
          retailer_name: "kapruka",
          listing_title: "HP ProBook 450 G10",
          product_url: "https://www.kapruka.com/example-probook",
          price_amount: 240000,
          currency: "LKR",
          availability_status: "in_stock",
          observed_at: "2026-12-01T09:00:00Z",
          age_hours: 300,
          is_stale: true,
          freshness_tier: "historical",
        },
      ],
      lowest_fresh_price_lkr: null,
      budget_status: "price_unavailable",
      price_note: "Historical retailer price (>24h) — budget fit not confirmed",
    };

    const res: AssistantRecommendResponse = {
      conversation_id: "10101010-1010-1010-1010-101010101010",
      response_mode: "deterministic_fallback",
      provider_used: "deterministic_fallback",
      failover_triggered: false,
      model_name: null,
      needs_clarification: false,
      clarification_questions: [],
      constraints: {
        max_budget_lkr: 300000,
        min_ram_gb: 16,
        min_storage_gb: null,
        cpu_brand: null,
        gpu_type: null,
        manufacturer: null,
        in_stock_only: false,
        exclude_stale: false,
        compare_requested: false,
        use_case_keywords: [],
      },
      answer: "Found 2 laptops.",
      recommendations: [freshLaptop, historicalLaptop],
      comparison: null,
      rag_citations: [],
      tool_calls_made: ["search_verified_laptops"],
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse(SAMPLE_HEALTH);
      if (url.includes("/api/v1/assistant/conversations?")) {
        return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
      }
      if (url.endsWith("/api/v1/assistant/recommend") && init?.method === "POST") {
        return jsonResponse(res);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(<App />);

    const input = await screen.findByLabelText("Ask about laptops, specs, or budget");
    await user.type(input, "16GB laptops under LKR 300,000{enter}");

    expect((await screen.findAllByText(/Recently checked/i)).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Historical price \(checked .*\) — not current/i)).toBeInTheDocument();
    expect(
      screen.getByText("Historical retailer price (>24h) — budget fit not confirmed"),
    ).toBeInTheDocument();
  });
});
