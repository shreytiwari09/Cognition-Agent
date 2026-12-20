// The FastAPI error body is { detail: string | ... }. Caught values are `unknown` under strict mode,
// so these helpers narrow them before reading `response`.
//
// They duck-type on `response` instead of using axios' isAxiosError(): the dev preview adapter
// (src/dev/mock.ts) rejects with plain Error objects that carry a `response`, and axios passes
// adapter rejections through unwrapped. Real AxiosErrors have the same `response` shape.
function responseOf(err: unknown): { status?: unknown; data?: unknown } | undefined {
  if (typeof err !== 'object' || err === null || !('response' in err)) return undefined
  const response = err.response
  return typeof response === 'object' && response !== null ? response : undefined
}

function rawDetail(err: unknown): unknown {
  const data = responseOf(err)?.data
  return typeof data === 'object' && data !== null && 'detail' in data ? data.detail : undefined
}

// The backend's `detail` when it is a non-empty string, otherwise the fallback
export function detailMessage(err: unknown, fallback: string): string {
  const d = rawDetail(err)
  return typeof d === 'string' && d ? d : fallback
}

// Like detailMessage, but also stringifies structured details (e.g. validation error lists)
export function detailText(err: unknown): string | undefined {
  const d = rawDetail(err)
  return d ? String(d) : undefined
}

export function httpStatus(err: unknown): number | undefined {
  const status = responseOf(err)?.status
  return typeof status === 'number' ? status : undefined
}

// Firebase errors carry a string `code` such as 'auth/operation-not-allowed'
export function firebaseErrorCode(err: unknown): string | undefined {
  return typeof err === 'object' && err !== null && 'code' in err && typeof err.code === 'string' ? err.code : undefined
}
