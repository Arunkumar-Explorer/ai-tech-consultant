import { z } from "zod";

export const EmailCategorySchema = z.enum([
  "how_to",
  "troubleshooting",
  "project_request",
  "refund_cancellation",
  "complaint",
  "quote_request",
  "follow_up",
]);

export type EmailCategory = z.infer<typeof EmailCategorySchema>;

export const HIGH_RISK_CATEGORIES: ReadonlySet<EmailCategory> = new Set<EmailCategory>([
  "refund_cancellation",
  "complaint",
  "quote_request",
]);

export const DatasetSplitSchema = z.enum(["dev", "held_out"]);
export type DatasetSplit = z.infer<typeof DatasetSplitSchema>;

export const IncomingEmailSchema = z.object({
  id: z.string().min(1),
  from: z.string().email(),
  fromName: z.string().min(1),
  subject: z.string().min(1),
  body: z.string().min(1),
  receivedAt: z.string().min(1),
  workspaceId: z.string().min(1).default("brilliant-directories"),
  expectedCategory: EmailCategorySchema.optional(),
  split: DatasetSplitSchema.optional(),
  hasPromptInjection: z.boolean().optional(),
});

export type IncomingEmail = z.infer<typeof IncomingEmailSchema>;

export const ClassificationResultSchema = z.object({
  category: EmailCategorySchema,
  confidence: z.number().min(0).max(1),
  reasoning: z.string().min(1),
  requiresSmartModel: z.boolean(),
  promptInjectionDetected: z.boolean(),
});

export type ClassificationResult = z.infer<typeof ClassificationResultSchema>;

export const KbSourceSchema = z.object({
  title: z.string(),
  url: z.string(),
  relevance: z.number(),
});

export type KbSource = z.infer<typeof KbSourceSchema>;

export const KbQueryResponseSchema = z.object({
  answer: z.string(),
  status: z.enum(["answered", "insufficient_evidence", "fallback"]),
  sources: z.array(KbSourceSchema),
  confidence: z.number(),
  needs_human: z.boolean(),
  escalation_id: z.number().optional(),
  telemetry: z
    .object({
      model: z.string().optional(),
      latency_ms: z.number().optional(),
      cost_inr: z.number().optional(),
      cached: z.boolean().optional(),
    })
    .optional(),
});

export type KbQueryResponse = z.infer<typeof KbQueryResponseSchema>;

export const StyleRuleSchema = z.object({
  id: z.string().min(1),
  version: z.number().int().positive(),
  rule: z.string().min(1),
  category: EmailCategorySchema.or(z.literal("all")),
  active: z.boolean(),
  createdAt: z.string().min(1),
  sourceFeedbackId: z.string().optional(),
});

export type StyleRule = z.infer<typeof StyleRuleSchema>;

export const AutonomyStateSchema = z.object({
  consecutiveUnedited: z.number().int().min(0),
  threshold: z.number().int().positive(),
  autoSendUnlocked: z.boolean(),
  revokedReason: z.string().nullable(),
  lastUpdatedAt: z.string(),
});

export type AutonomyState = z.infer<typeof AutonomyStateSchema>;

export const DraftRecordSchema = z.object({
  draftId: z.string().min(1),
  emailId: z.string().min(1),
  workspaceId: z.string().min(1),
  category: EmailCategorySchema,
  confidence: z.number().min(0).max(1),
  draftSubject: z.string().min(1),
  draftBody: z.string().min(1),
  modelUsed: z.string().min(1),
  kbStatus: z.enum(["answered", "insufficient_evidence", "fallback"]),
  kbSources: z.array(KbSourceSchema),
  appliedRuleVersions: z.array(z.number().int()),
  promptInjectionDetected: z.boolean(),
  autoSendEligible: z.boolean(),
  autoSendBlockReason: z.string().nullable(),
  status: z.enum(["pending_review", "approved_unedited", "edited", "auto_sent", "incident_reported"]),
  createdAt: z.string().min(1),
  telemetry: z.object({
    latencyMs: z.number(),
    inputTokens: z.number(),
    outputTokens: z.number(),
    costInr: z.number(),
  }),
});

export type DraftRecord = z.infer<typeof DraftRecordSchema>;

export const FeedbackSubmissionSchema = z.object({
  draftId: z.string().min(1),
  finalBody: z.string().min(1),
  reviewerNotes: z.string().optional(),
  newStyleRule: z.string().min(3).optional(),
  ruleCategory: EmailCategorySchema.or(z.literal("all")).optional(),
});

export type FeedbackSubmission = z.infer<typeof FeedbackSubmissionSchema>;

export const PostSendIncidentSchema = z.object({
  draftId: z.string().min(1),
  reason: z.string().min(3),
});

export type PostSendIncident = z.infer<typeof PostSendIncidentSchema>;

export const DraftRequestSchema = z.object({
  emailId: z.string().min(1).optional(),
  email: IncomingEmailSchema.optional(),
  forceSmartModel: z.boolean().optional(),
});

export type DraftRequest = z.infer<typeof DraftRequestSchema>;
