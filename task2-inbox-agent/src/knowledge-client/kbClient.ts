import { KbQueryResponseSchema, type KbQueryResponse } from "../types";

const DEFAULT_TASK1_URL = process.env.TASK1_API_URL ?? "http://127.0.0.1:8001";
const DEFAULT_TIMEOUT_MS = 5000;

export interface KbClientOptions {
  baseUrl?: string;
  timeoutMs?: number;
}

export class KnowledgeBrainClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;

  constructor(options: KbClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_TASK1_URL).replace(/\/+$/, "");
    this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  }

  async query(question: string, workspaceId = "brilliant-directories"): Promise<KbQueryResponse> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);

    try {
      const response = await fetch(`${this.baseUrl}/query`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          question,
          workspace_id: workspaceId,
          use_cache: true,
        }),
        signal: controller.signal,
      });

      if (!response.ok) {
        return this.fallbackResponse(`Task 1 KB returned HTTP ${response.status}`);
      }

      const rawJson: unknown = await response.json();
      const parsed = KbQueryResponseSchema.safeParse(rawJson);
      if (!parsed.success) {
        return this.fallbackResponse("Task 1 KB returned an unexpected response schema");
      }

      return parsed.data;
    } catch (error) {
      const message =
        error instanceof Error && error.name === "AbortError"
          ? `Task 1 KB request timed out after ${this.timeoutMs}ms`
          : `Task 1 KB unavailable: ${error instanceof Error ? error.message : String(error)}`;
      return this.fallbackResponse(message);
    } finally {
      clearTimeout(timer);
    }
  }

  private fallbackResponse(reason: string): KbQueryResponse {
    return {
      answer: `Knowledge Brain unavailable (${reason}). Draft conservatively without inventing product details, and escalate if specific documentation is required.`,
      status: "fallback",
      sources: [],
      confidence: 0,
      needs_human: true,
    };
  }
}
