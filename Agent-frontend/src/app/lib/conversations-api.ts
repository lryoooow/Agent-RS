import { apiFetch } from "./http";

export type LayerOverrideState = {
  visible?: boolean;
  opacity?: number;
  removed?: boolean;
};

export type MapViewportState = {
  center: [number, number];
  zoom: number;
};

export type ConversationWorkspaceState = {
  active_imagery_id?: string | null;
  layer_overrides?: Record<string, LayerOverrideState>;
  map_viewport?: MapViewportState | null;
};

export type ConversationItem = {
  id: string;
  title: string;
  scenario_id?: string | null;
  model_name?: string | null;
  message_count: number;
  layer_count?: number;
  layer_tags?: string[];
  workspace_state?: ConversationWorkspaceState;
  created_at: string;
  updated_at: string;
};

export type ConversationMessage = {
  id: string;
  role: string;
  content: string;
  status: string;
  // 后端 messages 接口随消息回传 metadata（含持久化的 geospatial_result/tool_result），
  // 会话重载时据此重现分析结果卡片，不再只剩纯文字。
  metadata?: Record<string, unknown> | null;
  created_at: string;
};

export type ConversationDetail = {
  messages: ConversationMessage[];
  workspace_state: ConversationWorkspaceState;
};

export async function listConversations(limit = 50): Promise<ConversationItem[]> {
  const response = await apiFetch(`/conversations?limit=${limit}`, {});
  const payload = (await response.json().catch(() => null)) as { conversations?: ConversationItem[] } | null;
  return payload?.conversations ?? [];
}

export async function fetchConversationDetail(conversationId: string): Promise<ConversationDetail> {
  const response = await apiFetch(`/conversations/${conversationId}/messages`, {});
  const payload = (await response.json().catch(() => null)) as {
    messages?: ConversationMessage[];
    workspace_state?: ConversationWorkspaceState;
  } | null;
  return {
    messages: payload?.messages ?? [],
    workspace_state: payload?.workspace_state ?? {},
  };
}

export async function listConversationMessages(conversationId: string): Promise<ConversationMessage[]> {
  const detail = await fetchConversationDetail(conversationId);
  return detail.messages;
}

export async function saveConversationWorkspaceState(
  conversationId: string,
  state: ConversationWorkspaceState,
): Promise<void> {
  await apiFetch(`/conversations/${conversationId}/workspace-state`, {
    method: "PATCH",
    json: state,
  });
}

// 后端已支持 PATCH 改名 / DELETE 删除（conversations.py），老前端 lib 未实现，这里补齐。
export async function renameConversation(conversationId: string, title: string): Promise<void> {
  await apiFetch(`/conversations/${conversationId}`, { method: "PATCH", json: { title } });
}

export async function deleteConversation(conversationId: string): Promise<void> {
  await apiFetch(`/conversations/${conversationId}`, { method: "DELETE" });
}
