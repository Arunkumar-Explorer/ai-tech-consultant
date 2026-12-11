import path from "node:path";
import cors from "cors";
import dotenv from "dotenv";
import express, { type Request, type Response } from "express";
import { z } from "zod";
import { EmailDrafter } from "./drafting/drafter";
import { EMAIL_DATASET, getCategoryCounts, getEmailById, getEmailsBySplit } from "./email/dataset";
import { FeedbackStore } from "./feedback/store";
import { KnowledgeBrainClient } from "./knowledge-client/kbClient";
import {
  DatasetSplitSchema,
  DraftRequestSchema,
  EmailCategorySchema,
  FeedbackSubmissionSchema,
  PostSendIncidentSchema,
} from "./types";

dotenv.config({ path: path.resolve(__dirname, "..", "..", ".env") });

const PORT = Number(process.env.TASK2_PORT ?? 8002);

export function createApp() {
  const app = express();
  app.use(cors());
  app.use(express.json({ limit: "1mb" }));

  const store = new FeedbackStore();
  const kbClient = new KnowledgeBrainClient();
  const drafter = new EmailDrafter({ kbClient, store });

  app.get("/health", (_req: Request, res: Response) => {
    res.json({
      status: "ok",
      service: "task2-inbox-agent",
      port: PORT,
      autonomy: store.getAutonomyState(),
    });
  });

  app.get("/emails", (req: Request, res: Response) => {
    let emails = [...EMAIL_DATASET];
    if (typeof req.query.split === "string") {
      const splitParsed = DatasetSplitSchema.safeParse(req.query.split);
      if (!splitParsed.success) {
        res.status(400).json({ error: "Invalid split parameter (expected 'dev' or 'held_out')" });
        return;
      }
      emails = getEmailsBySplit(splitParsed.data);
    }
    if (typeof req.query.category === "string") {
      const catParsed = EmailCategorySchema.safeParse(req.query.category);
      if (!catParsed.success) {
        res.status(400).json({ error: "Invalid category parameter" });
        return;
      }
      emails = emails.filter((e) => e.expectedCategory === catParsed.data);
    }
    res.json({
      total: emails.length,
      categoryCounts: getCategoryCounts(),
      emails,
    });
  });

  app.get("/emails/:id", (req: Request, res: Response) => {
    const id = req.params.id;
    if (typeof id !== "string") {
      res.status(400).json({ error: "Invalid email id" });
      return;
    }
    const email = getEmailById(id);
    if (!email) {
      res.status(404).json({ error: `Email '${id}' not found` });
      return;
    }
    res.json(email);
  });

  app.post("/draft", async (req: Request, res: Response) => {
    const parsed = DraftRequestSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid draft request", details: parsed.error.flatten() });
      return;
    }

    const email = parsed.data.email ?? (parsed.data.emailId ? getEmailById(parsed.data.emailId) : undefined);
    if (!email) {
      res.status(404).json({ error: "Provide a valid emailId from dataset or an email object" });
      return;
    }

    try {
      const draft = await drafter.draftReply(email, {
        ...(parsed.data.forceSmartModel !== undefined
          ? { forceSmartModel: parsed.data.forceSmartModel }
          : {}),
      });
      res.json(draft);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      res.status(500).json({ error: "Failed to generate draft", details: message });
    }
  });

  app.get("/drafts", (_req: Request, res: Response) => {
    res.json({ drafts: store.listDrafts() });
  });

  app.get("/drafts/:draftId", (req: Request, res: Response) => {
    const draftId = req.params.draftId;
    if (typeof draftId !== "string") {
      res.status(400).json({ error: "Invalid draftId" });
      return;
    }
    const draft = store.getDraft(draftId);
    if (!draft) {
      res.status(404).json({ error: `Draft '${draftId}' not found` });
      return;
    }
    res.json(draft);
  });

  app.post("/feedback", (req: Request, res: Response) => {
    const parsed = FeedbackSubmissionSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid feedback payload", details: parsed.error.flatten() });
      return;
    }
    try {
      const result = store.recordFeedback(parsed.data);
      res.json(result);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      res.status(404).json({ error: message });
    }
  });

  app.post("/incidents", (req: Request, res: Response) => {
    const parsed = PostSendIncidentSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid incident payload", details: parsed.error.flatten() });
      return;
    }
    try {
      const result = store.reportPostSendIncident(parsed.data.draftId, parsed.data.reason);
      res.json(result);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      res.status(404).json({ error: message });
    }
  });

  app.get("/style-rules", (_req: Request, res: Response) => {
    res.json({
      active: store.getActiveStyleRules(),
      all: store.getAllStyleRules(),
    });
  });

  app.post("/style-rules", (req: Request, res: Response) => {
    const schema = z.object({
      rule: z.string().min(3),
      category: EmailCategorySchema.or(z.literal("all")).default("all"),
    });
    const parsed = schema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid style rule payload", details: parsed.error.flatten() });
      return;
    }
    const created = store.addStyleRule(parsed.data.rule, parsed.data.category);
    res.status(201).json(created);
  });

  app.post("/style-rules/rollback", (req: Request, res: Response) => {
    const schema = z.object({
      targetVersion: z.number().int().positive(),
    });
    const parsed = schema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid rollback payload", details: parsed.error.flatten() });
      return;
    }
    res.json(store.rollbackStyleRules(parsed.data.targetVersion));
  });

  app.get("/autonomy", (_req: Request, res: Response) => {
    res.json(store.getAutonomyState());
  });

  app.get("/stats", (_req: Request, res: Response) => {
    res.json(store.getStats());
  });

  return app;
}

if (require.main === module) {
  const app = createApp();
  app.listen(PORT, "127.0.0.1", () => {
    console.log(`task2-inbox-agent listening on http://127.0.0.1:${PORT}`);
  });
}
