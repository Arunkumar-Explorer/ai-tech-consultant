import fs from "node:fs";
import path from "node:path";
import {
  HIGH_RISK_CATEGORIES,
  type AutonomyState,
  type DraftRecord,
  type EmailCategory,
  type FeedbackSubmission,
  type StyleRule,
} from "../types";

export const AUTONOMY_THRESHOLD = 20;

export interface FeedbackEntry {
  id: string;
  draftId: string;
  emailId: string;
  category: EmailCategory;
  wasEdited: boolean;
  editDistanceRatio: number;
  reviewerNotes?: string | undefined;
  createdAt: string;
}

interface StoreData {
  autonomy: AutonomyState;
  styleRules: StyleRule[];
  drafts: Record<string, DraftRecord>;
  feedback: FeedbackEntry[];
}

export function normalizeForComparison(text: string): string {
  return text
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => line.trim().replace(/\s+/g, " "))
    .filter((line) => line.length > 0)
    .join("\n")
    .trim();
}

export function computeEditRatio(originalText: string, finalText: string): number {
  const a = normalizeForComparison(originalText);
  const b = normalizeForComparison(finalText);
  if (a === b) return 0;
  const maxLen = Math.max(a.length, b.length, 1);
  let prefix = 0;
  const minLen = Math.min(a.length, b.length);
  while (prefix < minLen && a[prefix] === b[prefix]) {
    prefix++;
  }
  let suffix = 0;
  while (
    suffix < minLen - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix++;
  }
  const changed = maxLen - prefix - suffix;
  return Number((changed / maxLen).toFixed(4));
}

export class FeedbackStore {
  private readonly filePath: string;
  private data: StoreData;

  constructor(filePath?: string) {
    this.filePath =
      filePath ?? path.resolve(__dirname, "..", "..", "data", "feedback_store.json");
    this.data = this.load();
  }

  private createDefaultData(): StoreData {
    const now = new Date().toISOString();
    return {
      autonomy: {
        consecutiveUnedited: 0,
        threshold: AUTONOMY_THRESHOLD,
        autoSendUnlocked: false,
        revokedReason: null,
        lastUpdatedAt: now,
      },
      styleRules: [
        {
          id: "rule_v1",
          version: 1,
          rule: "Keep responses concise, polite, and structured with clear next steps. Never invent pricing, timelines, or product features not grounded in Knowledge Brain evidence.",
          category: "all",
          active: true,
          createdAt: now,
        },
      ],
      drafts: {},
      feedback: [],
    };
  }

  private load(): StoreData {
    try {
      if (fs.existsSync(this.filePath)) {
        const raw = fs.readFileSync(this.filePath, "utf-8");
        const parsed = JSON.parse(raw) as StoreData;
        if (parsed && parsed.autonomy && Array.isArray(parsed.styleRules)) {
          return parsed;
        }
      }
    } catch {
      // Fall back to fresh default store if file is missing or corrupted
    }
    const fresh = this.createDefaultData();
    this.save(fresh);
    return fresh;
  }

  private save(data: StoreData = this.data): void {
    const dir = path.dirname(this.filePath);
    if (!fs.existsSync(dir)) {
      fs.mkdirSync(dir, { recursive: true });
    }
    fs.writeFileSync(this.filePath, JSON.stringify(data, null, 2), "utf-8");
  }

  getAutonomyState(): AutonomyState {
    return { ...this.data.autonomy };
  }

  evaluateAutoSendEligibility(options: {
    category: EmailCategory;
    promptInjectionDetected: boolean;
    kbNeedsHuman: boolean;
    confidence: number;
  }): { eligible: boolean; reason: string | null } {
    if (HIGH_RISK_CATEGORIES.has(options.category)) {
      return {
        eligible: false,
        reason: `Hard-blocked: category '${options.category}' is high-risk and always requires human review.`,
      };
    }

    if (options.promptInjectionDetected) {
      return {
        eligible: false,
        reason: "Hard-blocked: potential prompt injection detected in incoming email.",
      };
    }

    if (options.kbNeedsHuman) {
      return {
        eligible: false,
        reason: "Hard-blocked: Knowledge Brain flagged insufficient evidence or requires human escalation.",
      };
    }

    if (options.confidence < 0.75) {
      return {
        eligible: false,
        reason: `Hard-blocked: classification confidence (${options.confidence.toFixed(2)}) is below 0.75.`,
      };
    }

    if (!this.data.autonomy.autoSendUnlocked) {
      return {
        eligible: false,
        reason: `Autonomy not yet unlocked (${this.data.autonomy.consecutiveUnedited}/${this.data.autonomy.threshold} consecutive unedited drafts).`,
      };
    }

    return { eligible: true, reason: null };
  }

  saveDraft(draft: DraftRecord): void {
    this.data.drafts[draft.draftId] = draft;
    this.save();
  }

  getDraft(draftId: string): DraftRecord | undefined {
    return this.data.drafts[draftId];
  }

  listDrafts(limit = 50): DraftRecord[] {
    return Object.values(this.data.drafts)
      .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
      .slice(0, limit);
  }

  getActiveStyleRules(category?: EmailCategory): StyleRule[] {
    return this.data.styleRules
      .filter((r) => r.active && (r.category === "all" || r.category === category))
      .sort((a, b) => a.version - b.version);
  }

  getAllStyleRules(): StyleRule[] {
    return [...this.data.styleRules].sort((a, b) => a.version - b.version);
  }

  addStyleRule(
    rule: string,
    category: EmailCategory | "all" = "all",
    sourceFeedbackId?: string
  ): StyleRule {
    const maxVersion = this.data.styleRules.reduce((max, r) => Math.max(max, r.version), 0);
    const nextVersion = maxVersion + 1;
    const newRule: StyleRule = {
      id: `rule_v${nextVersion}`,
      version: nextVersion,
      rule: rule.trim(),
      category,
      active: true,
      createdAt: new Date().toISOString(),
      ...(sourceFeedbackId !== undefined ? { sourceFeedbackId } : {}),
    };
    this.data.styleRules.push(newRule);
    this.save();
    return newRule;
  }

  rollbackStyleRules(targetVersion: number): {
    targetVersion: number;
    activeRules: StyleRule[];
    deactivatedCount: number;
  } {
    let deactivatedCount = 0;
    for (const rule of this.data.styleRules) {
      if (rule.version > targetVersion) {
        if (rule.active) deactivatedCount++;
        rule.active = false;
      } else {
        rule.active = true;
      }
    }
    this.save();
    return {
      targetVersion,
      activeRules: this.getActiveStyleRules(),
      deactivatedCount,
    };
  }

  recordFeedback(submission: FeedbackSubmission): {
    feedback: FeedbackEntry;
    autonomy: AutonomyState;
    addedRule: StyleRule | null;
    draft: DraftRecord;
  } {
    const draft = this.data.drafts[submission.draftId];
    if (!draft) {
      throw new Error(`Draft not found: ${submission.draftId}`);
    }

    const normalizedOriginal = normalizeForComparison(draft.draftBody);
    const normalizedFinal = normalizeForComparison(submission.finalBody);
    const wasEdited = normalizedOriginal !== normalizedFinal;
    const editDistanceRatio = computeEditRatio(draft.draftBody, submission.finalBody);
    const now = new Date().toISOString();

    if (wasEdited) {
      const wasUnlocked = this.data.autonomy.autoSendUnlocked;
      this.data.autonomy.consecutiveUnedited = 0;
      this.data.autonomy.autoSendUnlocked = false;
      this.data.autonomy.revokedReason = wasUnlocked
        ? `Autonomy revoked: draft ${draft.draftId} was edited during review.`
        : "Counter reset: draft was edited during review.";
      draft.status = "edited";
    } else {
      this.data.autonomy.consecutiveUnedited += 1;
      if (this.data.autonomy.consecutiveUnedited >= this.data.autonomy.threshold) {
        this.data.autonomy.autoSendUnlocked = true;
        this.data.autonomy.revokedReason = null;
      }
      draft.status = "approved_unedited";
    }

    this.data.autonomy.lastUpdatedAt = now;

    const feedbackId = `fb_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const entry: FeedbackEntry = {
      id: feedbackId,
      draftId: draft.draftId,
      emailId: draft.emailId,
      category: draft.category,
      wasEdited,
      editDistanceRatio,
      ...(submission.reviewerNotes !== undefined
        ? { reviewerNotes: submission.reviewerNotes }
        : {}),
      createdAt: now,
    };

    this.data.feedback.push(entry);

    let addedRule: StyleRule | null = null;
    if (submission.newStyleRule && submission.newStyleRule.trim().length > 0) {
      addedRule = this.addStyleRule(
        submission.newStyleRule,
        submission.ruleCategory ?? draft.category,
        feedbackId
      );
    } else {
      this.save();
    }

    return {
      feedback: entry,
      autonomy: this.getAutonomyState(),
      addedRule,
      draft: { ...draft },
    };
  }

  reportPostSendIncident(draftId: string, reason: string): {
    autonomy: AutonomyState;
    draft: DraftRecord;
  } {
    const draft = this.data.drafts[draftId];
    if (!draft) {
      throw new Error(`Draft not found: ${draftId}`);
    }

    const now = new Date().toISOString();
    draft.status = "incident_reported";
    this.data.autonomy.consecutiveUnedited = 0;
    this.data.autonomy.autoSendUnlocked = false;
    this.data.autonomy.revokedReason = `Post-send incident on ${draftId}: ${reason}`;
    this.data.autonomy.lastUpdatedAt = now;
    this.save();

    return {
      autonomy: this.getAutonomyState(),
      draft: { ...draft },
    };
  }

  getStats(): {
    totalDrafts: number;
    totalFeedback: number;
    uneditedCount: number;
    editedCount: number;
    editRate: number;
    autonomy: AutonomyState;
  } {
    const totalFeedback = this.data.feedback.length;
    const uneditedCount = this.data.feedback.filter((f) => !f.wasEdited).length;
    const editedCount = totalFeedback - uneditedCount;
    return {
      totalDrafts: Object.keys(this.data.drafts).length,
      totalFeedback,
      uneditedCount,
      editedCount,
      editRate: totalFeedback > 0 ? Number((editedCount / totalFeedback).toFixed(4)) : 0,
      autonomy: this.getAutonomyState(),
    };
  }
}
