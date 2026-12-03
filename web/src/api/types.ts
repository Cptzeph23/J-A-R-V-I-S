import type { components } from "./schema";

type S = components["schemas"];

export type Device = S["Device"];
export type TokenResponse = S["TokenResponse"];
export type Conversation = S["Conversation"];
export type Message = S["Message"];
export type Workflow = S["Workflow"];
export type WorkflowDetail = S["WorkflowDetail"];
export type Step = S["Step"];
export type Approval = S["Approval"];
export type Integration = S["Integration"];
export type Notification = S["Notification"];
export type Preferences = S["Preferences"];
export type CategoryPreference = S["CategoryPreference"];
export type QuietHours = S["QuietHours"];
export type AgentSettings = S["AgentSettings"];
export type Permission = S["GrantedPermissionsEnum"];
export type Priority = S["NotificationPriorityEnum"];
export type NotificationCategory = S["CategoryEnum"];
export type IntegrationKind = S["IntegrationKindEnum"];
export type SocialAccount = S["SocialAccount"];
export type SocialPost = S["SocialPost"];
export type MfaChallenge = S["MfaChallengeResponse"];
export type MfaStatus = S["MfaStatus"];
export type MfaEnrollment = S["MfaEnrollment"];

export interface SocialAnalytics {
  available: boolean;
  reason: string | null;
  window_days: number;
  published_count: number;
  measured_count: number;
  totals: { reactions: number; comments: number; shares: number } | null;
  data_as_of: string | null;
  not_collected: string[];
}

export interface Page<T> {
  results: T[];
  next_cursor: string | null;
}

export interface ErrorBody {
  code: string;
  message: string;
  details: unknown;
  request_id: string | null;
}

export interface Money {
  amount_minor: number;
  currency: string;
}

/* Dashboard cards are free-form objects in the OpenAPI document, so they are typed here from
 * docs/06-api-contracts.md. A card that is not available carries no figures. */

export interface CardBase {
  available: boolean;
  reason: string | null;
  source: string;
  data_as_of: string | null;
}

export interface RangeInfo {
  preset: string;
  from: string;
  to: string;
  from_date: string;
  to_date: string;
  timezone: string;
}

export interface SpendingCard extends CardBase {
  currency?: string;
  total?: Money;
  included_count?: number;
  by_merchant?: { merchant: string; total: Money; count: number }[];
  by_category?: { category_id: string | null; category: string; total: Money }[];
  by_account?: { account_id: string; account: string; total: Money }[];
  by_day?: { date: string; total: Money; count: number }[];
  by_hour?: { hour: number; total: Money }[];
  untimed?: Money;
  top_transactions?: {
    id: string;
    posted_on: string;
    merchant: string | null;
    category: string | null;
    amount: Money;
  }[];
  excluded?: { count: number; by_reason: Record<string, number> };
  unverified_included?: number;
  definition_version?: string;
}

export interface CallsCard extends CardBase {
  collecting?: boolean;
  received?: number;
  missed?: number;
  outgoing?: number;
  rejected?: number;
  total_duration_seconds?: number;
  by_day?: {
    date: string;
    received: number;
    missed: number;
    outgoing: number;
    rejected: number;
    duration_seconds: number;
  }[];
}

export interface MessagesCard extends CardBase {
  collecting?: boolean;
  sent?: number;
  received?: number;
  by_day?: { date: string; sent: number; received: number }[];
}

export interface EmailCard extends CardBase {
  degraded?: boolean;
  account?: string;
  unread?: number;
  important_unread?: number;
  needs_reply?: number;
  scope_note?: string;
}

export interface ActivityCard extends CardBase {
  pending_approvals?: number;
  unread_notifications?: {
    total: number;
    by_priority: Record<Priority, number>;
  };
  active_workflows?: number;
}

export interface DashboardSummary {
  range: RangeInfo;
  spending: SpendingCard;
  calls: CallsCard;
  messages: MessagesCard;
  email: EmailCard;
  activity: ActivityCard;
}

export type RangePreset = "today" | "week" | "month";

/** What the workflow event stream sends on every change. */
export interface WorkflowSnapshot {
  workflow: WorkflowDetail;
  approvals: Approval[];
  answer: Message | null;
}
