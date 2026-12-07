// 星穹算力台统一接口客户端（支持鉴权注入、流式 SSE 解析、二进制下载与 WebSocket 构造）

const TOKEN_STORAGE_KEY = "colab_nexus_session_token";

// 401 鉴权失效全局监听回调
let onUnauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // 忽略无痕模式存储受限
  }
}

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  skipAuth?: boolean;
  signal?: AbortSignal;
}

// 发起标准 JSON 请求并统一提取中文报错信息
export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {}
): Promise<T> {
  const { method = "GET", body, headers = {}, skipAuth = false, signal } = options;
  const finalHeaders: Record<string, string> = { ...headers };

  if (!skipAuth) {
    const token = getStoredToken();
    if (token) {
      finalHeaders["Authorization"] = `Bearer ${token}`;
    }
  }

  let fetchBody: BodyInit | undefined;
  if (body instanceof FormData) {
    fetchBody = body;
  } else if (body !== undefined) {
    finalHeaders["Content-Type"] = "application/json";
    fetchBody = JSON.stringify(body);
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: finalHeaders,
      body: fetchBody,
      signal
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError("请求已取消", 0, "ABORTED");
    }
    throw new ApiError("无法连接到星穹后端服务，请检查服务是否已启动", 0, "NETWORK_ERROR");
  }

  if (response.status === 401 && !skipAuth) {
    setStoredToken(null);
    onUnauthorizedHandler?.();
  }

  const contentType = response.headers.get("content-type") || "";
  let parsed: unknown = null;

  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  } else {
    try {
      parsed = await response.text();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    let detail = `请求失败（状态码 ${response.status}）`;
    let code: string | undefined;
    if (parsed && typeof parsed === "object") {
      const obj = parsed as Record<string, unknown>;
      if (typeof obj.detail === "string" && obj.detail.trim()) {
        detail = obj.detail;
      } else if (Array.isArray(obj.detail)) {
        detail = obj.detail
          .map((item) =>
            typeof item === "object" && item && "msg" in item
              ? String((item as { msg: unknown }).msg)
              : String(item)
          )
          .join("；");
      } else if (typeof obj.message === "string" && obj.message.trim()) {
        detail = obj.message;
      }
      if (typeof obj.code === "string") {
        code = obj.code;
      }
    } else if (typeof parsed === "string" && parsed.trim()) {
      detail = parsed.slice(0, 200);
    }
    throw new ApiError(detail, response.status, code);
  }

  return parsed as T;
}

// 带鉴权下载二进制或文本文件并触发浏览器保存
export async function apiDownloadFile(
  path: string,
  fallbackFilename: string
): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const response = await fetch(path, { headers });
  if (response.status === 401) {
    setStoredToken(null);
    onUnauthorizedHandler?.();
    throw new ApiError("登录态已失效，请重新登录", 401);
  }
  if (!response.ok) {
    let detail = `导出下载失败（状态码 ${response.status}）`;
    try {
      const errJson = await response.json();
      if (errJson?.detail) detail = String(errJson.detail);
    } catch {
      // 忽略解析异常
    }
    throw new ApiError(detail, response.status);
  }

  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const match = /filename\*?=(?:UTF-8''|")?([^";\n]+)/i.exec(disposition);
  const filename = match ? decodeURIComponent(match[1].replace(/"/g, "")) : fallbackFilename;

  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// 对接 /v1/chat/completions 流式事件输出（兼容标准 OpenAI SSE 块与非流式回退）
export async function streamChatCompletion(
  payload: {
    model: string;
    messages: Array<{ role: string; content: string }>;
    temperature?: number;
    max_tokens?: number;
    stream: true;
  },
  callbacks: {
    onDelta: (chunkText: string) => void;
    onMeta?: (meta: Record<string, unknown>) => void;
    signal?: AbortSignal;
  }
): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json"
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch("/v1/chat/completions", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
    signal: callbacks.signal
  });

  if (response.status === 401) {
    setStoredToken(null);
    onUnauthorizedHandler?.();
    throw new ApiError("登录态已失效，请重新登录", 401);
  }

  if (!response.ok) {
    let detail = `对话流式请求失败（状态码 ${response.status}）`;
    try {
      const errJson = await response.json();
      if (errJson?.detail) detail = String(errJson.detail);
    } catch {
      // 忽略
    }
    throw new ApiError(detail, response.status);
  }

  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    // 若后端返回了非流式回退 JSON，仍平滑展示内容
    const data = await response.json();
    const content = data?.choices?.[0]?.message?.content;
    if (typeof content === "string") {
      callbacks.onDelta(content);
    }
    if (data?.x_nexus_meta) {
      callbacks.onMeta?.(data.x_nexus_meta);
    }
    return;
  }

  if (!response.body) {
    throw new ApiError("浏览器未返回可读流", 500);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || !line.startsWith("data:")) continue;
      const dataStr = line.slice(5).trim();
      if (dataStr === "[DONE]") {
        return;
      }
      try {
        const parsed = JSON.parse(dataStr);
        const delta = parsed?.choices?.[0]?.delta?.content;
        if (typeof delta === "string" && delta.length > 0) {
          callbacks.onDelta(delta);
        }
        if (parsed?.x_nexus_meta) {
          callbacks.onMeta?.(parsed.x_nexus_meta);
        }
      } catch {
        // 忽略半包心跳
      }
    }
  }
}

// 构造附带会话令牌的同源 WebSocket 地址
export function buildWebSocketUrl(path: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const token = getStoredToken() || "";
  const sep = path.includes("?") ? "&" : "?";
  return `${protocol}//${window.location.host}${path}${sep}token=${encodeURIComponent(token)}`;
}

// 构造附带会话令牌的同源 SSE 地址
export function buildSseUrl(path: string): string {
  const token = getStoredToken() || "";
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}token=${encodeURIComponent(token)}`;
}
