import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClientError, assistantApi } from "../api/client";
import type {
  AssistantRecommendResponse,
  ChatMessageItem,
  ConversationSummary,
  HealthResponse,
  LaptopComparisonPayload,
  ProductConstraints,
  RagCitationMetadata,
  VerifiedLaptopSummary,
} from "../types/assistant";
import { createRequestId } from "../utils/formatters";

export function useRecoSmartChat() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [isLoadingList, setIsLoadingList] = useState(false);

  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [activeConstraints, setActiveConstraints] = useState<ProductConstraints | null>(null);
  const [latestRecommendations, setLatestRecommendations] = useState<VerifiedLaptopSummary[]>([]);
  const [latestComparison, setLatestComparison] = useState<LaptopComparisonPayload | null>(null);
  const [latestRagCitations, setLatestRagCitations] = useState<RagCitationMetadata[]>([]);
  const [selectedCompareIds, setSelectedCompareIds] = useState<string[]>([]);

  const [isSending, setIsSending] = useState(false);
  const [isLoadingConversation, setIsLoadingConversation] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [lastRequestMeta, setLastRequestMeta] = useState<AssistantRecommendResponse | null>(null);

  const inFlightRef = useRef(false);
  const lastFailedQueryRef = useRef<{ query: string; requestId: string } | null>(null);

  const refreshHealthAndList = useCallback(async () => {
    setIsLoadingList(true);
    try {
      const [h, list] = await Promise.all([
        assistantApi.getHealth(),
        assistantApi.listConversations(30, 0),
      ]);
      setHealth(h);
      setHealthError(null);
      setConversations(list.items);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setHealthError(err.message);
      } else {
        setHealthError("Unable to reach the RecoSmart backend.");
      }
    } finally {
      setIsLoadingList(false);
    }
  }, []);

  useEffect(() => {
    void refreshHealthAndList();
  }, [refreshHealthAndList]);

  const refreshConversations = useCallback(async () => {
    try {
      const list = await assistantApi.listConversations(30, 0);
      setConversations(list.items);
    } catch {
      // Non-fatal; keep existing sidebar list visible
    }
  }, []);

  const resetActiveSession = useCallback(() => {
    setActiveConversationId(null);
    setMessages([]);
    setActiveConstraints(null);
    setLatestRecommendations([]);
    setLatestComparison(null);
    setLatestRagCitations([]);
    setSelectedCompareIds([]);
    setLastRequestMeta(null);
    setErrorMessage(null);
    lastFailedQueryRef.current = null;
  }, []);

  const startNewConversation = useCallback(async () => {
    setErrorMessage(null);
    try {
      const created = await assistantApi.createConversation();
      setActiveConversationId(created.id);
      setMessages([]);
      setActiveConstraints(null);
      setLatestRecommendations([]);
      setLatestComparison(null);
      setLatestRagCitations([]);
      setSelectedCompareIds([]);
      setLastRequestMeta(null);
      lastFailedQueryRef.current = null;
      await refreshConversations();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Failed to create a new conversation.",
      );
    }
  }, [refreshConversations]);

  const selectConversation = useCallback(async (conversationId: string) => {
    setIsLoadingConversation(true);
    setErrorMessage(null);
    try {
      const detail = await assistantApi.getConversation(conversationId);
      setActiveConversationId(detail.id);
      setMessages(
        detail.turns.map((turn) => ({
          id: turn.id,
          role: turn.role,
          content: turn.content,
          createdAt: turn.created_at,
          responseMode: turn.response_mode,
        })),
      );
      setActiveConstraints(
        detail.active_constraints && Object.keys(detail.active_constraints).length > 0
          ? (detail.active_constraints as unknown as ProductConstraints)
          : null,
      );
      setLatestRecommendations([]);
      setLatestComparison(null);
      setLatestRagCitations([]);
      setSelectedCompareIds([]);
      setLastRequestMeta(null);
      lastFailedQueryRef.current = null;
    } catch (err) {
      setErrorMessage(
        err instanceof ApiClientError
          ? err.message
          : "Failed to load the selected conversation.",
      );
    } finally {
      setIsLoadingConversation(false);
    }
  }, []);

  const sendMessage = useCallback(
    async (rawText: string): Promise<boolean> => {
      const trimmed = rawText.trim();
      if (!trimmed || inFlightRef.current) {
        return false;
      }

      inFlightRef.current = true;
      setIsSending(true);
      setErrorMessage(null);

      const requestId =
        lastFailedQueryRef.current && lastFailedQueryRef.current.query === trimmed
          ? lastFailedQueryRef.current.requestId
          : createRequestId();

      const optimisticUserMsg: ChatMessageItem = {
        id: `user-${requestId}`,
        role: "user",
        content: trimmed,
        createdAt: new Date().toISOString(),
      };

      setMessages((prev) => [...prev, optimisticUserMsg]);

      try {
        const res = activeConversationId
          ? await assistantApi.sendConversationMessage(activeConversationId, {
              message: trimmed,
              request_id: requestId,
            })
          : await assistantApi.recommendLaptops({
              query: trimmed,
              request_id: requestId,
            });

        lastFailedQueryRef.current = null;
        if (res.conversation_id) {
          setActiveConversationId(res.conversation_id);
        }
        setActiveConstraints(res.constraints);
        setLatestRecommendations(res.recommendations);
        setLatestComparison(res.comparison);
        setLatestRagCitations(res.rag_citations);
        setLastRequestMeta(res);
        setSelectedCompareIds(
          res.recommendations.slice(0, 2).map((r) => r.configuration_id),
        );

        const assistantMsg: ChatMessageItem = {
          id: `assistant-${requestId}`,
          role: "assistant",
          content: res.answer,
          createdAt: new Date().toISOString(),
          responseMode: res.response_mode,
          providerUsed: res.provider_used,
          failoverTriggered: res.failover_triggered,
          modelName: res.model_name,
          needsClarification: res.needs_clarification,
          clarificationQuestions: res.clarification_questions,
          constraints: res.constraints,
          recommendations: res.recommendations,
          comparison: res.comparison,
          ragCitations: res.rag_citations,
          toolCallsMade: res.tool_calls_made,
        };

        setMessages((prev) => [...prev, assistantMsg]);
        await refreshConversations();
        return true;
      } catch (err) {
        lastFailedQueryRef.current = { query: trimmed, requestId };
        // Remove optimistic user message so failed turn is not shown as persisted
        setMessages((prev) => prev.filter((m) => m.id !== optimisticUserMsg.id));
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "An unexpected error occurred while contacting RecoSmart.",
        );
        return false;
      } finally {
        inFlightRef.current = false;
        setIsSending(false);
      }
    },
    [activeConversationId, refreshConversations],
  );

  const deleteConversation = useCallback(
    async (conversationId: string) => {
      setErrorMessage(null);
      try {
        await assistantApi.deleteConversation(conversationId);
        setConversations((prev) => prev.filter((c) => c.id !== conversationId));
        if (activeConversationId === conversationId) {
          resetActiveSession();
        }
      } catch (err) {
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to delete conversation.",
        );
      }
    },
    [activeConversationId, resetActiveSession],
  );

  const toggleCompareSelection = useCallback((configId: string) => {
    setSelectedCompareIds((prev) => {
      if (prev.includes(configId)) {
        return prev.filter((id) => id !== configId);
      }
      if (prev.length >= 4) {
        return [...prev.slice(1), configId];
      }
      return [...prev, configId];
    });
  }, []);

  return {
    health,
    healthError,
    conversations,
    isLoadingList,
    activeConversationId,
    messages,
    activeConstraints,
    latestRecommendations,
    latestComparison,
    latestRagCitations,
    selectedCompareIds,
    isSending,
    isLoadingConversation,
    errorMessage,
    lastRequestMeta,
    refreshHealthAndList,
    startNewConversation,
    selectConversation,
    sendMessage,
    deleteConversation,
    toggleCompareSelection,
    clearError: () => setErrorMessage(null),
  };
}
