import type {
  AssistantRecommendRequest,
  AssistantRecommendResponse,
  ConversationDetailResponse,
  ConversationListResponse,
  ConversationMessageRequest,
  ConversationSummary,
  HealthResponse,
} from "../types/assistant";

const RAW_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
const API_V1_PREFIX = `${RAW_BASE_URL}/api/v1`;

export class ApiClientError extends Error {
  readonly status: number;
  readonly isNetworkError: boolean;

  constructor(message: string, status = 0, isNetworkError = false) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.isNetworkError = isNetworkError;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_V1_PREFIX}${path}`, {
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
      ...init,
    });
  } catch {
    throw new ApiClientError(
      "Unable to reach the RecoSmart backend service. Verify the FastAPI server is running.",
      0,
      true,
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  let data: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      if (!response.ok) {
        throw new ApiClientError(`Server error (HTTP ${response.status}).`, response.status);
      }
      throw new ApiClientError("Received an invalid JSON response from the backend.", response.status);
    }
  }

  if (!response.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data && typeof data.detail === "string"
        ? data.detail
        : `Request failed with HTTP ${response.status}.`;
    throw new ApiClientError(detail, response.status);
  }

  if (data === null) {
    throw new ApiClientError("Backend returned an empty response.", response.status);
  }

  return data as T;
}

export const assistantApi = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/health", { method: "GET" });
  },

  listConversations(limit = 30, offset = 0): Promise<ConversationListResponse> {
    return requestJson<ConversationListResponse>(
      `/assistant/conversations?limit=${limit}&offset=${offset}`,
      { method: "GET" },
    );
  },

  createConversation(): Promise<ConversationSummary> {
    return requestJson<ConversationSummary>("/assistant/conversations", {
      method: "POST",
    });
  },

  getConversation(conversationId: string): Promise<ConversationDetailResponse> {
    return requestJson<ConversationDetailResponse>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}`,
      { method: "GET" },
    );
  },

  sendConversationMessage(
    conversationId: string,
    payload: ConversationMessageRequest,
  ): Promise<AssistantRecommendResponse> {
    return requestJson<AssistantRecommendResponse>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}/messages`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  recommendLaptops(
    payload: AssistantRecommendRequest,
  ): Promise<AssistantRecommendResponse> {
    return requestJson<AssistantRecommendResponse>("/assistant/recommend", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deleteConversation(conversationId: string): Promise<void> {
    return requestJson<void>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    );
  },
};
