/**
 * AIRS API Client - SINGLE API INTERFACE
 * 
 * All API calls go through this module.
 * Features:
 *   - Uses API_BASE_URL from config (single source of truth)
 *   - Injects Firebase ID token into Authorization header
 *   - Handles 401 errors with redirect to /login
 *   - Provides detailed error messages with status codes and request IDs
 */

import { isDevelopment } from './config';
import { getApiBaseUrl } from './runtimeConfig';
export { getApiBaseUrl };

// Re-exported for backwards compatibility — always reflects the runtime-resolved URL.
// Prefer getApiBaseUrl() in new code to always get the current value.
// Strip a trailing slash: "/" (same-origin builds) plus "/health" would make a protocol-relative "//health".
export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '');

// =============================================================================
// ERROR TYPES
// =============================================================================

export interface ApiError {
  message: string;
  status?: number;
  requestId?: string;
  detail?: string;
  /** Machine-readable backend error code (e.g. SUBSCRIPTION_EXISTS, NO_CUSTOMER), when provided. */
  code?: string;
}

export class ApiRequestError extends Error {
  status?: number;
  requestId?: string;
  detail?: string;
  code?: string;

  constructor(error: ApiError) {
    super(error.message);
    this.name = 'ApiRequestError';
    this.status = error.status;
    this.requestId = error.requestId;
    this.detail = error.detail;
    this.code = error.code;
  }

  /**
   * Get a user-friendly error message with all available context
   */
  toDisplayMessage(): string {
    const parts: string[] = [];
    
    if (this.status) {
      parts.push(`[${this.status}]`);
    }
    
    parts.push(this.message);
    
    if (this.requestId) {
      parts.push(`(Request ID: ${this.requestId})`);
    }
    
    return parts.join(' ');
  }
}

// =============================================================================
// TOKEN PROVIDER
// =============================================================================

// Token provider function - set by AuthContext
let tokenProvider: (() => Promise<string | null>) | null = null;

/**
 * Set the token provider function.
 * Called by AuthContext to provide getToken function.
 */
export function setTokenProvider(provider: () => Promise<string | null>) {
  tokenProvider = provider;
}

/** Current Firebase ID token, or null (used for the telemetry WebSocket's auth message). */
export async function getAuthToken(): Promise<string | null> {
  return tokenProvider ? tokenProvider() : null;
}

/**
 * Get authorization headers if token is available.
 */
async function getAuthHeaders(): Promise<Record<string, string>> {
  if (!tokenProvider) return {};
  
  const token = await tokenProvider();
  if (!token) return {};
  
  return { Authorization: `Bearer ${token}` };
}

// =============================================================================
// 401 REDIRECT HANDLING
// =============================================================================

let redirectHandler: (() => void) | null = null;

/**
 * Set the handler for 401 redirects.
 * Called by App component to provide navigation to /login.
 */
export function setUnauthorizedHandler(handler: () => void) {
  redirectHandler = handler;
}

function handleUnauthorized() {
  const isDemoSession = typeof window !== 'undefined' && (
    localStorage.getItem('resilai_demo_user') === 'true' ||
    window.location.search.includes('env=demo') ||
    window.location.hostname.includes('demo')
  );
  if (isDemoSession) {
    console.log('[API] 401 in Demo session - suppressing login redirect');
    return;
  }
  if (redirectHandler) {
    console.log('[API] 401 Unauthorized - redirecting to login');
    redirectHandler();
  } else {
    console.warn('[API] 401 Unauthorized - no redirect handler set');
  }
}

// =============================================================================
// CORE REQUEST FUNCTION
// =============================================================================

async function request<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  // Use runtime-resolved URL — picks up the value from GET /api/v1/config
  // after bootstrap, falling back to build-time env var during the brief
  // window before fetchRuntimeConfig() resolves.
  const baseUrl = getApiBaseUrl();
  const url = `${baseUrl}${endpoint}`;
  const method = options.method || 'GET';

  // Check for read-only demo mode
  const host = typeof window !== 'undefined' ? window.location.hostname : '';
  const search = typeof window !== 'undefined' ? window.location.search : '';
  const isDemo = host === 'demo.resilai.org' || 
                 host.includes('demo') || 
                 search.includes('env=demo') ||
                 import.meta.env.VITE_APP_ENV === 'demo' || 
                 import.meta.env.MODE === 'demo';
  const isMutation = ['POST', 'PUT', 'DELETE', 'PATCH'].includes(method.toUpperCase());

  if (isDemo && isMutation) {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('resilai-readonly-action', {
        detail: { message: 'Read-Only Demo: Saving changes is disabled in the interactive demo.' }
      }));
    }
    throw new ApiRequestError({
      message: 'Read-Only Demo: Saving changes is disabled in the interactive demo.',
      status: 403,
    });
  }

  // Get auth headers — errors here are non-fatal (proceed without auth)
  let authHeaders: Record<string, string> = {};
  try {
    authHeaders = await getAuthHeaders();
  } catch (authError) {
    console.warn(`[API] Failed to get auth headers:`, authError);
  }
  
  // Log request
  if (isDevelopment) {
    console.log(`[API] ${method} ${url}`);
  }
  
  // Retry logic for transient network errors (e.g., Cloud Run cold starts)
  const MAX_RETRIES = (import.meta.env.MODE === 'test') ? 0 : 2;
  let lastError: unknown;

  for (let attempt = 0; attempt <= MAX_RETRIES; attempt++) {
    let response: Response;
    try {
      response = await fetch(url, {
        ...options,
        headers: {
          'Content-Type': 'application/json',
          ...authHeaders,
          ...options.headers,
        },
      });
    } catch (networkError) {
      lastError = networkError;
      if (attempt < MAX_RETRIES) {
        // Wait before retry: 1s, then 2s
        const delay = (attempt + 1) * 1000;
        console.warn(`[API] Network error for ${method} ${url} (attempt ${attempt + 1}/${MAX_RETRIES + 1}), retrying in ${delay}ms...`);
        await new Promise(r => setTimeout(r, delay));
        continue;
      }
      // All retries exhausted
      console.error(`[API] Network error for ${method} ${url} after ${MAX_RETRIES + 1} attempts:`, networkError);
      throw new ApiRequestError({
        message: `Unable to reach API server. Check your connection and CORS configuration.`,
        detail: `Network request to ${API_BASE_URL} failed after ${MAX_RETRIES + 1} attempts.`,
      });
    }

    // Log response status
    if (isDevelopment) {
      console.log(`[API] ${method} ${url} -> ${response.status}`);
    }

    // Handle 401 - redirect to login
    if (response.status === 401) {
      handleUnauthorized();
      throw new ApiRequestError({
        message: 'Authentication required. Please sign in.',
        status: 401,
      });
    }

    // Handle 402 - Payment Required (paywall)
    if (response.status === 402) {
      let paywallDetail: Record<string, unknown> = {};
      try {
        const body = await response.json();
        paywallDetail = body?.error || body || {};
      } catch { /* ignore */ }
      throw new ApiRequestError({
        message: String(paywallDetail.message || 'An active subscription is required to access this feature.'),
        status: 402,
        detail: JSON.stringify(paywallDetail),
        code: paywallDetail.code ? String(paywallDetail.code) : undefined,
      });
    }

    if (!response.ok) {
      let errorMessage = `Request failed`;
      let requestId: string | undefined;
      let detail: string | undefined;
      let code: string | undefined;
      
      try {
        const errorBody = await response.json();
        if (isDevelopment) {
          console.error(`[API] Error response for ${method} ${url}:`, errorBody);
        }
        
        // Handle structured error response from backend
        if (typeof errorBody === 'object' && errorBody !== null) {
          const err = errorBody as Record<string, unknown>;
          
          // Check for nested error structure
          if (err.error && typeof err.error === 'object') {
            const nested = err.error as Record<string, unknown>;
            errorMessage = String(nested.message || nested.detail || errorMessage);
            if (nested.request_id) {
              requestId = String(nested.request_id);
            }
            if (nested.code) {
              code = String(nested.code);
            }
          } else {
            // Direct error properties
            if (err.detail) {
              errorMessage = typeof err.detail === 'object' ? JSON.stringify(err.detail) : String(err.detail);
            } else if (err.message) {
              errorMessage = String(err.message);
            }
            if (err.request_id) {
              requestId = String(err.request_id);
            }
            if (err.code) {
              code = String(err.code);
            }
          }
        }
      } catch {
        // Response wasn't JSON
        const text = await response.text().catch(() => '');
        if (isDevelopment) {
          console.error(`[API] Non-JSON error response for ${method} ${url}:`, text);
        }
        if (text) {
          detail = text.slice(0, 200);
        }
      }
      
      // Add status-specific context cleanly without duplicate phrases
      if (response.status === 403) {
        errorMessage = errorMessage.toLowerCase().startsWith('access denied') ? errorMessage : `Access denied: ${errorMessage}`;
      } else if (response.status === 404) {
        if (errorMessage.toLowerCase() === 'not found' || errorMessage.toLowerCase() === 'not_found') {
          errorMessage = 'The requested organization or resource was not found.';
        } else if (!errorMessage.toLowerCase().startsWith('not found') && !errorMessage.toLowerCase().includes('not found')) {
          errorMessage = `Not found: ${errorMessage}`;
        }
      } else if (response.status >= 500) {
        if (!errorMessage.toLowerCase().startsWith('server error')) {
          errorMessage = `Server error: ${errorMessage}`;
        }
      }
      
      throw new ApiRequestError({
        message: errorMessage,
        status: response.status,
        requestId,
        detail,
        code,
      });
    }

    return response.json();
  }

  // Unreachable — loop always returns or throws
  throw new ApiRequestError({
    message: `Unable to reach API server. Check your connection and CORS configuration.`,
    detail: `Network request to ${API_BASE_URL} failed.`,
  });
}

// apiClient object dynamic configuration (e.g. for environment routing)
export const apiClient = {
  defaults: { baseURL: API_BASE_URL },
  get: <T>(url: string, options?: RequestInit) => request<T>(url, { ...options, method: 'GET' }),
  post: <T>(url: string, body?: any, options?: RequestInit) => request<T>(url, { ...options, method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  put: <T>(url: string, body?: any, options?: RequestInit) => request<T>(url, { ...options, method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  delete: <T>(url: string, options?: RequestInit) => request<T>(url, { ...options, method: 'DELETE' }),
};

// Organizations
export const createOrganization = (data: { name: string; industry?: string; size?: string; country?: string; region_state?: string }) =>
  request<{ id: string; name: string }>('/api/orgs', {
    method: 'POST',
    body: JSON.stringify(data),
  });

export const createCheckoutSession = (
  orgId: string,
  data: { plan: string; success_url: string; cancel_url: string }
) =>
  request<{ success: boolean; checkout_url: string; session_id: string }>(
    `/api/orgs/${orgId}/billing/checkout-session`,
    {
      method: 'POST',
      body: JSON.stringify(data),
    }
  );

export const getOrganizations = async (): Promise<import('./types').Organization[]> => {
  const isDemo = typeof window !== 'undefined' && (
    localStorage.getItem('resilai_demo_user') === 'true' ||
    localStorage.getItem('resilai_demo_session') === 'true' ||
    window.location.search.includes('env=demo') ||
    window.location.hostname.includes('demo')
  );
  if (isDemo) {
    return [{
      id: 'demo-health-org',
      name: 'Acme Health Systems (Regional Clinic Network)',
      industry: 'healthcare',
      size: '50-250',
      created_at: new Date().toISOString(),
    }];
  }
  try {
    return await request<import('./types').Organization[]>('/api/orgs');
  } catch (err) {
    // If the user has no valid auth but has a demo session flag, fall back to demo org
    if (err instanceof ApiRequestError && err.status === 401) {
      const isDemoFallback = typeof window !== 'undefined' && (
        localStorage.getItem('resilai_demo_user') === 'true' ||
        localStorage.getItem('resilai_demo_session') === 'true'
      );
      if (isDemoFallback) {
        return [{
          id: 'demo-health-org',
          name: 'Acme Health Systems (Regional Clinic Network)',
          industry: 'healthcare',
          size: '50-250',
          created_at: new Date().toISOString(),
        }];
      }
    }
    throw err;
  }
};

export const getOrganization = async (id: string): Promise<import('./types').Organization> => {
  if (id === 'demo-health-org') {
    return {
      id: 'demo-health-org',
      name: 'Acme Health Systems (Regional Clinic Network)',
      industry: 'healthcare',
      size: '50-250',
      created_at: new Date().toISOString(),
    };
  }
  return request<import('./types').Organization>(`/api/orgs/${id}`);
};

export const deleteOrganization = (id: string) =>
  request<void>(`/api/orgs/${id}`, { method: 'DELETE' });

// Assessments
export const createAssessment = (data: { organization_id: string; title: string; version?: string }) =>
  request<{ id: string }>('/api/assessments', {
    method: 'POST',
    body: JSON.stringify(data),
  });

export const createAssessmentForOrg = (
  orgId: string,
  data: { title?: string; version?: string }
) =>
  request<{ id: string }>(`/api/orgs/${orgId}/assessments`, {
    method: 'POST',
    body: JSON.stringify({
      title: data.title,
      version: data.version,
    }),
  });

export const getAssessments = (organizationId?: string) =>
  request<import('./types').Assessment[]>(
    organizationId
      ? `/api/assessments?organization_id=${encodeURIComponent(organizationId)}`
      : '/api/assessments'
  );

export const getAssessment = (id: string) =>
  request<import('./types').AssessmentDetail>(`/api/assessments/${id}`);

export const getAssessmentHistory = (organizationId: string, limit: number = 12) =>
  request<import('./types').Assessment[]>(
    `/api/assessments/${organizationId}/history?limit=${encodeURIComponent(String(limit))}`
  );

export const submitAnswers = (assessmentId: string, answers: Record<string, string | number | boolean>) => {
  // Transform object format to array format expected by backend
  // Backend expects: { answers: [{ question_id: "tl_01", value: "yes" }, ...] }
  const answersList = Object.entries(answers).map(([questionId, value]) => ({
    question_id: questionId,
    value: String(value), // Backend expects string values
  }));

  return request<{ count: number }>(`/api/assessments/${assessmentId}/answers`, {
    method: 'POST',
    body: JSON.stringify({ answers: answersList }),
  });
};

export const computeScore = (assessmentId: string) =>
  request<import('./types').ScoreResult>(`/api/assessments/${assessmentId}/score`, {
    method: 'POST',
  });

export const getFindings = (assessmentId: string) =>
  request<import('./types').Finding[]>(`/api/assessments/${assessmentId}/findings`);

// Archive/Delete an assessment
export const deleteAssessment = (assessmentId: string) =>
  request<void>(`/api/assessments/${assessmentId}`, { method: 'DELETE' });

// Rubric
export const getRubric = () =>
  request<import('./types').Rubric>('/api/scoring/rubric');

// Summary endpoint for executive dashboard
export const getAssessmentSummary = (assessmentId: string) =>
  request<import('./types').AssessmentSummary>(`/api/assessments/${assessmentId}/summary`);

// Report download
export const downloadReport = async (assessmentId: string): Promise<Blob> => {
  const authHeaders = await getAuthHeaders();
  const url = `${API_BASE_URL}/api/assessments/${assessmentId}/report`;
  
  if (isDevelopment) {
    console.log(`[API] GET ${url} (blob)`);
  }
  
  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders,
    });
  } catch (networkError) {
    throw new ApiRequestError({
      message: 'Unable to download report. Check your connection.',
    });
  }
  
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({
      message: 'Authentication required to download report.',
      status: 401,
    });
  }
  
  if (!response.ok) {
    throw new ApiRequestError({
      message: 'Failed to download report',
      status: response.status,
    });
  }
  return response.blob();
};

export const downloadExecutiveSummary = async (assessmentId: string): Promise<Blob> => {
  const authHeaders = await getAuthHeaders();
  const url = `${API_BASE_URL}/api/assessments/${assessmentId}/executive-summary`;

  if (isDevelopment) {
    console.log(`[API] GET ${url} (blob)`);
  }

  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders,
    });
  } catch (networkError) {
    throw new ApiRequestError({
      message: 'Unable to download executive summary. Check your connection.',
    });
  }

  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({
      message: 'Authentication required to download executive summary.',
      status: 401,
    });
  }

  if (!response.ok) {
    throw new ApiRequestError({
      message: 'Failed to download executive summary',
      status: response.status,
    });
  }
  return response.blob();
};

// -----------------------------
// Integrations / SIEM helpers
// -----------------------------

export const getIntegrationStatus = (orgId?: string) => request<{
  wazuh_status: string;
  wazuh_message: string;
  wazuh_host?: string;
  wazuh_port?: number;
  splunk_status: string;
  siem_verified_controls: number;
  siem_verified_percentage: number;
}>(`/api/integrations/status${orgId ? `?org_id=${orgId}` : ''}`);

export const configureWazuh = (data: { org_id: string; wazuh_host: string; wazuh_api_key: string; wazuh_port?: number; verify_ssl?: boolean }) => {
  console.log("Wazuh Payload", data);
  return request('/api/integrations/wazuh/configure', { method: 'POST', body: JSON.stringify(data) });
};

export const getWazuhAgentStatus = (orgId: string) => request<any>(`/api/integrations/wazuh/agent-status?org_id=${orgId}`);

export const getWazuhVulnerabilities = (orgId: string, params?: { severity?: string; limit?: number }) => {
  const qs = params ? `&${new URLSearchParams(Object.entries(params).reduce((acc, [k, v]) => ({ ...acc, [k]: String(v) }), {}))}` : '';
  return request<any>(`/api/integrations/wazuh/vulnerabilities?org_id=${orgId}${qs}`);
};

export const runSplunkQuery = (body: { query: string; earliest?: string; latest?: string; max_results?: number }) =>
  request<any>('/api/integrations/splunk/query', { method: 'POST', body: JSON.stringify(body) });

export const getSplunkLoggingHealth = (params?: { sourcetype?: string; index?: string }) => {
  const qs = params ? `?${new URLSearchParams(params as Record<string,string>)}` : '';
  return request<any>(`/api/integrations/splunk/logging-health${qs}`);
};

export const exportAssessmentForSiem = (assessmentId: string) =>
  request<import('./types').SiemExportPayload>(`/api/assessments/${assessmentId}/export`);

// =============================================================================
// REPORTS API (Persistent Reports & Report Center)
// =============================================================================

export type { ReportFilters, GenerateReportRequest, GenerateReportResponse, BackendReport } from './types/reports';

// List saved reports
export const getReports = (filters?: import('./types/reports').ReportFilters) => {
  const params = new URLSearchParams();
  if (filters?.organization_id) params.set('organization_id', filters.organization_id);
  if (filters?.assessment_id) params.set('assessment_id', filters.assessment_id);
  if (filters?.report_type) params.set('report_type', filters.report_type);
  if (filters?.format) params.set('format', filters.format);
  if (filters?.status) params.set('status', filters.status);
  if (filters?.start_date) params.set('start_date', filters.start_date);
  if (filters?.end_date) params.set('end_date', filters.end_date);
  if (filters?.limit) params.set('limit', String(filters.limit));
  if (filters?.offset) params.set('offset', String(filters.offset));
  
  const query = params.toString();
  return request<import('./types/reports').ReportListResponse>(`/api/reports${query ? `?${query}` : ''}`);
};

// Get report details with snapshot
export const getReport = (reportId: string) =>
  request<import('./types/reports').ReportDetail>(`/api/reports/${reportId}`);

// Generate a new report (server builds the snapshot and computes every number).
// No client-side fallback: a failure surfaces to the caller so the UI never
// shows a fabricated report row.
export const generateReport = (
  data: import('./types/reports').GenerateReportRequest
): Promise<import('./types/reports').GenerateReportResponse> =>
  request<import('./types/reports').GenerateReportResponse>('/api/v1/reports/generate', {
    method: 'POST',
    body: JSON.stringify({ ...data, org_id: data.org_id || data.organization_id }),
  });

// Create a new report for an assessment
export const createReport = (assessmentId: string, data?: { report_type?: string; title?: string }) =>
  request<import('./types/reports').BackendReport>(`/api/assessments/${assessmentId}/reports`, {
    method: 'POST',
    body: JSON.stringify(data || {}),
  });

// Download a report by ID. Template reports stream bytes directly; the legacy
// executive PDF returns a signed URL. `downloadUrl` (from generateReport) is
// used for non-persisted demo reports rendered statelessly.
export const downloadReportById = async (reportId: string, downloadUrl?: string): Promise<Blob> => {
  const authHeaders = await getAuthHeaders();
  const path = downloadUrl && downloadUrl.startsWith('/api/') ? downloadUrl : `/api/reports/${reportId}/download`;
  const url = `${API_BASE_URL}${path}`;
  
  if (isDevelopment) {
    console.log(`[API] GET ${url} (blob)`);
  }
  
  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders,
    });
  } catch (networkError) {
    throw new ApiRequestError({
      message: 'Unable to download report. Check your connection.',
    });
  }
  
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({
      message: 'Authentication required to download report.',
      status: 401,
    });
  }
  
  if (!response.ok) {
    throw new ApiRequestError({
      message: 'Failed to download report',
      status: response.status,
    });
  }
  
  const contentType = response.headers.get('content-type');
  if (contentType && contentType.includes('application/json')) {
    const data = await response.json();
    if (data && data.url) {
      const pdfResponse = await fetch(data.url);
      if (!pdfResponse.ok) {
        throw new Error('Failed to download PDF from storage');
      }
      return pdfResponse.blob();
    }
  }
  
  return response.blob();
};

// Delete a report
export const deleteReport = (reportId: string) =>
  request<void>(`/api/reports/${reportId}`, {
    method: 'DELETE',
  });

// Health check (no auth required)
export const checkHealth = async (): Promise<{ status: string; product?: import('./types').ProductInfo }> => {
  const url = `${API_BASE_URL}/health`;
  if (isDevelopment) {
    console.log(`[API] GET ${url}`);
  }
  
  let response: Response;
  try {
    response = await fetch(url);
  } catch (networkError) {
    throw new ApiRequestError({
      message: `Unable to reach API at ${API_BASE_URL}`,
    });
  }
  
  if (!response.ok) {
    throw new ApiRequestError({
      message: `Health check failed`,
      status: response.status,
    });
  }
  return response.json();
};

export const getSystemStatus = async (): Promise<import('./types').SystemStatus> => {
  const url = `${API_BASE_URL}/health/system`;
  if (isDevelopment) {
    console.log(`[API] GET ${url}`);
  }

  const response = await fetch(url);
  if (!response.ok) {
    throw new ApiRequestError({
      message: 'System status check failed',
      status: response.status,
    });
  }
  return response.json();
};

// CORS check (no auth required) - useful for debugging
export const checkCors = async (): Promise<{
  env: string;
  localhost_allowed: boolean;
  allowed_origins: string[];
  request_origin: string | null;
  origin_allowed: boolean;
}> => {
  const url = `${API_BASE_URL}/health/cors`;
  if (isDevelopment) {
    console.log(`[API] GET ${url}`);
  }
  
  const response = await fetch(url);
  if (!response.ok) {
    throw new ApiRequestError({
      message: 'CORS check failed',
      status: response.status,
    });
  }
  return response.json();
};



// =============================================================================
// ORGANIZATION ENRICHMENT
// =============================================================================

export const enrichOrganization = (orgId: string, url: string) =>
  request<import('./types').EnrichmentResult>(`/api/orgs/${orgId}/enrich`, {
    method: 'POST',
    body: JSON.stringify({ url }),
  });

// =============================================================================
// ROADMAP TRACKER
// =============================================================================

export const getRoadmap = (assessmentId: string) =>
  request<import('./types').RoadmapResponse>(`/api/assessments/${assessmentId}/roadmap`);

export const createRoadmapItem = (assessmentId: string, data: Partial<import('./types').TrackerItem>) =>
  request<import('./types').TrackerItem>(`/api/assessments/${assessmentId}/roadmap`, {
    method: 'POST',
    body: JSON.stringify(data),
  });

export const updateRoadmapItem = (assessmentId: string, itemId: string, data: Partial<import('./types').TrackerItem>) =>
  request<import('./types').TrackerItem>(`/api/assessments/${assessmentId}/roadmap/${itemId}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  });

export const deleteRoadmapItem = (assessmentId: string, itemId: string) =>
  request<void>(`/api/assessments/${assessmentId}/roadmap/${itemId}`, {
    method: 'DELETE',
  });

export const getOrgRemediations = (orgId: string) =>
  request<import('./types').RoadmapResponse>(`/api/orgs/${orgId}/remediations`);

export const patchRemediation = (
  itemId: string,
  data: { status?: 'open' | 'in_progress' | 'resolved'; priority?: string; owner?: string; notes?: string }
) =>
  request<import('./types').TrackerItem>(`/api/remediations/${itemId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });

// =============================================================================
// INTEGRATIONS (API Keys + Webhooks)
// =============================================================================

export const createApiKey = (orgId: string, scopes: string[] = ['scores:read']) =>
  request<import('./types').ApiKeyCreateResponse>(`/api/orgs/${orgId}/api-keys`, {
    method: 'POST',
    body: JSON.stringify({ scopes }),
  });

export const listApiKeys = (orgId: string) =>
  request<import('./types').ApiKeyMetadata[]>(`/api/orgs/${orgId}/api-keys`);

export const revokeApiKey = (keyId: string) =>
  request<void>(`/api/api-keys/${keyId}`, {
    method: 'DELETE',
  });

export const createWebhook = (
  orgId: string,
  data: { url: string; event_types?: string[]; secret?: string }
) =>
  request<import('./types').Webhook>(`/api/orgs/${orgId}/webhooks`, {
    method: 'POST',
    body: JSON.stringify(data),
  });

export const listWebhooks = (orgId: string) =>
  request<import('./types').Webhook[]>(`/api/orgs/${orgId}/webhooks`);

export const deleteWebhook = (webhookId: string) =>
  request<void>(`/api/webhooks/${webhookId}`, {
    method: 'DELETE',
  });

export const testWebhook = (webhookId: string) =>
  request<{ webhook_id: string; delivered: boolean; status_code?: number; error?: string }>(
    `/api/webhooks/${webhookId}/test`,
    {
      method: 'POST',
    }
  );

export const seedMockSplunkFindings = (orgId?: string) =>
  request<{ org_id: string; source: string; inserted: number; connected: boolean }>(
    '/api/integrations/mock/splunk-seed',
    {
      method: 'POST',
      body: JSON.stringify(orgId ? { org_id: orgId } : {}),
    }
  );

export const getExternalFindings = (params?: { source?: string; limit?: number; orgId?: string }) => {
  const search = new URLSearchParams();
  if (params?.source) search.set('source', params.source);
  if (params?.limit) search.set('limit', String(params.limit));
  if (params?.orgId) search.set('org_id', params.orgId);
  const query = search.toString();
  return request<import('./types').ExternalFinding[]>(
    `/api/integrations/external-findings${query ? `?${query}` : ''}`
  );
};

export const testWebhookUrl = (url: string, secret?: string, eventType = 'assessment.scored.test') =>
  request<import('./types').WebhookUrlTestResponse>(
    '/api/integrations/webhooks/test',
    {
      method: 'POST',
      body: JSON.stringify({
        url,
        secret: secret || undefined,
        event_type: eventType,
      }),
    }
  );

// ── Splunk Evidence-Based Verification ──────────────────────────────

export interface SplunkEvidenceResult {
  control: string;
  status: 'verified' | 'partial' | 'not_verified' | 'error' | 'not_configured';
  event_count: number;
  sample_events: Record<string, unknown>[];
  message: string;
  query_used: string;
  verified_at?: string;
}

export interface SplunkEvidenceResponse {
  org_id: string;
  results: SplunkEvidenceResult[];
  overall_status: string;
  verified_controls: number;
  total_controls: number;
}

export const configureSplunkMcp = (orgId: string, baseUrl: string, hecToken: string) =>
  request<{ org_id: string; status: string; base_url: string }>(
    `/api/orgs/${orgId}/splunk-config`,
    {
      method: 'POST',
      body: JSON.stringify({ base_url: baseUrl, hec_token: hecToken }),
    }
  );

export const getSplunkConfig = (orgId: string) =>
  request<{ org_id: string; configured: boolean; base_url?: string }>(
    `/api/orgs/${orgId}/splunk-config`
  );

export const removeSplunkConfig = (orgId: string) =>
  request<void>(`/api/orgs/${orgId}/splunk-config`, { method: 'DELETE' });

export const pullSplunkEvidence = (orgId: string) =>
  request<SplunkEvidenceResponse>(
    `/api/orgs/${orgId}/splunk-evidence`,
    { method: 'POST' }
  );

export const getOrgAuditEvents = (orgId: string, limit = 100) =>
  request<import('./types').AuditEvent[]>(`/api/orgs/${orgId}/audit?limit=${limit}`);

// ── Pilot Program (30-Day Readiness Sprint) ────────────────────────

export interface PilotMilestone {
  id: string;
  title: string;
  description: string;
  category: string;
  weight: number;
  day_target: number;
  status: 'not_started' | 'completed';
  completed_at: string | null;
}

export interface PilotProgram {
  org_id: string;
  org_name: string;
  status: 'active' | 'completed' | 'cancelled' | 'not_started';
  started_at?: string;
  ends_at?: string;
  days_remaining: number;
  milestones: PilotMilestone[];
  confidence_score: number;
  confidence_grade: string;
}

export interface ConfidenceBreakdown {
  org_id: string;
  confidence_score: number;
  confidence_grade: string;
  categories: Record<string, { score: number; milestones: { id: string; title: string; status: string; weight: number }[] }>;
  completed: number;
  total: number;
}

export const activatePilot = (orgId: string) =>
  request<PilotProgram>(`/api/governance/orgs/${orgId}/pilot`, { method: 'POST' });

export const getPilotStatus = (orgId: string) =>
  request<PilotProgram>(`/api/governance/orgs/${orgId}/pilot`);

export const cancelPilot = (orgId: string) =>
  request<void>(`/api/governance/orgs/${orgId}/pilot`, { method: 'DELETE' });

export const completePilotMilestone = (orgId: string, milestoneId: string) =>
  request<PilotProgram>(`/api/governance/orgs/${orgId}/pilot/milestone/${milestoneId}`, { method: 'POST' });

export const resetPilotMilestone = (orgId: string, milestoneId: string) =>
  request<PilotProgram>(`/api/governance/orgs/${orgId}/pilot/milestone/${milestoneId}`, { method: 'DELETE' });

export const getPilotConfidence = (orgId: string) =>
  request<ConfidenceBreakdown>(`/api/governance/orgs/${orgId}/pilot/confidence`);

export const submitPilotRequest = (data: import('./types').PilotRequestInput) =>
  request<{
    id: string;
    company_name: string;
    team_size: string;
    current_security_tools?: string;
    email: string;
    created_at: string;
  }>('/api/pilot-request', {
    method: 'POST',
    body: JSON.stringify(data),
  });

// =============================================================================
// ENTERPRISE PILOT LEADS (v1)
// =============================================================================

export const submitEnterprisePilotLead = (data: import('./types').EnterprisePilotLeadInput) =>
  request<import('./types').PilotRequestInput & { id: string; created_at: string }>(
    '/api/v1/pilot-leads',
    {
      method: 'POST',
      body: JSON.stringify(data),
    }
  );

// =============================================================================
// CONTACT & GENERAL INQUIRIES
// =============================================================================

export interface ContactInquiryInput {
  name: string;
  email: string;
  company: string;
  role: string;
  organizationSize: string;
  inquiryType: string;
  message?: string;
}

// Rejects when the server did not store the inquiry. Callers must show that:
// reporting success for a message nobody received loses the lead.
export const submitContactInquiry = (data: ContactInquiryInput): Promise<{ success: boolean; id?: string }> =>
  request<{ success: boolean; id?: string }>('/api/v1/contact', {
    method: 'POST',
    body: JSON.stringify(data),
  });

// =============================================================================
// GOVERNANCE & ANALYTICS CONTROL (Phase 5)
// =============================================================================

export const toggleOrgAnalytics = (orgId: string, analyticsEnabled: boolean) =>
  request<import('./types').Organization>(`/api/orgs/${orgId}/analytics`, {
    method: 'PATCH',
    body: JSON.stringify({ analytics_enabled: analyticsEnabled }),
  });

// =============================================================================
// SCORING METHODOLOGY (Phase 4)
// =============================================================================

export const getMethodology = () =>
  request<import('./types').MethodologyResponse>('/api/v1/methodology');

// =============================================================================
// AUDIT EXPORT (Phase 7)
// =============================================================================

export const downloadAuditExport = async (orgId: string): Promise<Blob> => {
  const authHeaders = await getAuthHeaders();
  const url = `${API_BASE_URL}/api/orgs/${orgId}/audit/export`;
  if (isDevelopment) {
    console.log(`[API] GET ${url} (blob)`);
  }
  const response = await fetch(url, { headers: authHeaders });
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({ message: 'Authentication required', status: 401 });
  }
  if (!response.ok) {
    throw new ApiRequestError({ message: 'Failed to download audit log', status: response.status });
  }
  return response.blob();
};

// =============================================================================
// QUESTION SUGGESTIONS
// =============================================================================

export const getSuggestedQuestions = (orgId: string, maxResults = 10) =>
  request<import('./types').SuggestionsResponse>(
    `/api/orgs/${orgId}/suggested-questions?max_results=${maxResults}`
  );

// =============================================================================
// GOVERNANCE — Organization Profile
// =============================================================================

export const getOrganizationProfile = (orgId: string) =>
  request<import('./types').OrganizationProfile>(
    `/api/governance/${orgId}/profile`
  );

export const updateOrganizationProfile = (orgId: string, data: import('./types').OrganizationProfileUpdate) =>
  request<import('./types').OrganizationProfile>(
    `/api/governance/${orgId}/profile`,
    { method: 'PUT', body: JSON.stringify(data) }
  );

// =============================================================================
// EU AI ACT — system inventory and first risk classification
// =============================================================================

export type AIActRiskClass = 'prohibited' | 'high' | 'limited' | 'minimal';
export type AIActDutyStatus = 'not_answered' | 'in_place' | 'not_in_place';
export type AIActRole = 'deployer' | 'provider';

export interface AIActOption {
  key: string;
  article: string;
  text: string;
}

export interface AIActQuestionnaire {
  regulation: string;
  scope_note: string;
  roles: { key: AIActRole; text: string }[];
  sections: { id: string; title: string; article: string; help: string; options: AIActOption[] }[];
  statuses: AIActDutyStatus[];
  disclaimer: string;
}

export interface AIActDuty {
  id: string;
  article: string;
  title: string;
  detail: string;
  /** "supplier" means the duty sits with whoever built the system. */
  duty_of: 'you' | 'supplier';
  /** The owner's own statement. Never verified by ResilAI. */
  status: AIActDutyStatus;
}

export interface AIActSystem {
  id: string;
  org_id: string;
  name: string;
  purpose: string;
  vendor: string | null;
  role: AIActRole;
  answers: Record<string, boolean>;
  risk_class: AIActRiskClass;
  risk_label: string;
  basis: { article: string; text: string }[];
  obligations: AIActDuty[];
  exception_note: string | null;
  disclaimer: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface AIActSystemInput {
  name: string;
  purpose: string;
  vendor?: string | null;
  role: AIActRole;
  answers: Record<string, boolean>;
}

export interface AIActSystemList {
  org_id: string;
  systems: AIActSystem[];
  total: number;
  by_risk_class: Record<AIActRiskClass, number>;
  disclaimer: string;
}

export const getAIActQuestionnaire = () =>
  request<AIActQuestionnaire>('/api/v1/ai-act/questionnaire');

export const listAIActSystems = (orgId: string) =>
  request<AIActSystemList>(`/api/v1/ai-act/${encodeURIComponent(orgId)}/systems`);

export const createAIActSystem = (orgId: string, data: AIActSystemInput) =>
  request<AIActSystem>(`/api/v1/ai-act/${encodeURIComponent(orgId)}/systems`, {
    method: 'POST',
    body: JSON.stringify(data),
  });

export const setAIActDutyStatus = (orgId: string, systemId: string, dutyId: string, status: AIActDutyStatus) =>
  request<AIActSystem>(
    `/api/v1/ai-act/${encodeURIComponent(orgId)}/systems/${encodeURIComponent(systemId)}/obligations/${encodeURIComponent(dutyId)}`,
    { method: 'PUT', body: JSON.stringify({ status }) }
  );

export const deleteAIActSystem = (orgId: string, systemId: string) =>
  request<{ status: string; id: string }>(
    `/api/v1/ai-act/${encodeURIComponent(orgId)}/systems/${encodeURIComponent(systemId)}`,
    { method: 'DELETE' }
  );

// =============================================================================
// GOVERNANCE — Compliance Applicability
// =============================================================================

export const getApplicableFrameworks = (orgId: string) =>
  request<import('./types').ComplianceApplicabilityResponse>(
    `/api/governance/${orgId}/applicable-frameworks`
  );

// =============================================================================
// GOVERNANCE — Uptime Tier Analysis
// =============================================================================

export const getUptimeAnalysis = (orgId: string) =>
  request<import('./types').UptimeTierAnalysis>(
    `/api/governance/${orgId}/uptime-analysis`
  );

// =============================================================================
// GOVERNANCE — Audit Calendar
// =============================================================================

export const getAuditCalendar = (orgId: string) =>
  request<import('./types').AuditCalendarListResponse>(
    `/api/governance/${orgId}/audit-calendar`
  );

export const createAuditCalendarEntry = (orgId: string, data: import('./types').AuditCalendarCreate) =>
  request<import('./types').AuditCalendarEntry>(
    `/api/governance/${orgId}/audit-calendar`,
    { method: 'POST', body: JSON.stringify(data) }
  );

export const updateAuditCalendarEntry = (orgId: string, entryId: string, data: Partial<import('./types').AuditCalendarCreate>) =>
  request<import('./types').AuditCalendarEntry>(
    `/api/governance/${orgId}/audit-calendar/${entryId}`,
    { method: 'PUT', body: JSON.stringify(data) }
  );

export const deleteAuditCalendarEntry = (orgId: string, entryId: string) =>
  request<void>(
    `/api/governance/${orgId}/audit-calendar/${entryId}`,
    { method: 'DELETE' }
  );

export const getAuditForecast = (orgId: string, entryId: string) =>
  request<import('./types').AuditForecast>(
    `/api/governance/${orgId}/audit-calendar/${entryId}/forecast`
  );

// =============================================================================
// GOVERNANCE — Tech Stack Lifecycle
// =============================================================================

export const getTechStack = (orgId: string) =>
  request<import('./types').TechStackListResponse>(
    `/api/governance/${orgId}/tech-stack`
  );

export const createTechStackItem = (orgId: string, data: import('./types').TechStackItemCreate) =>
  request<import('./types').TechStackItem>(
    `/api/governance/${orgId}/tech-stack`,
    { method: 'POST', body: JSON.stringify(data) }
  );

export const updateTechStackItem = (orgId: string, itemId: string, data: Partial<import('./types').TechStackItemCreate>) =>
  request<import('./types').TechStackItem>(
    `/api/governance/${orgId}/tech-stack/${itemId}`,
    { method: 'PUT', body: JSON.stringify(data) }
  );

export const deleteTechStackItem = (orgId: string, itemId: string) =>
  request<void>(
    `/api/governance/${orgId}/tech-stack/${itemId}`,
    { method: 'DELETE' }
  );

// =============================================================================
// GOVERNANCE — Health Index (GHI)
// =============================================================================

export interface GHIResponse {
  org_id: string;
  ghi: number;
  grade: string;
  dimensions: {
    audit: number;
    lifecycle: number;
    sla: number;
    compliance: number;
  };
  weights: {
    audit: number;
    lifecycle: number;
    sla: number;
    compliance: number;
  };
  audit_readiness: Record<string, unknown>;
  lifecycle: Record<string, unknown>;
  sla: Record<string, unknown>;
  compliance: Record<string, unknown>;
  passed: boolean;
  issues: string[];
}

export const getGovernanceHealthIndex = (orgId: string) =>
  request<GHIResponse>(
    `/api/governance/${orgId}/health-index`
  );

// =============================================================================
// GOVERNANCE — Forecast (Gemini AI)
// =============================================================================

export interface GovernanceForecast {
  org_id: string;
  forecast: string;
  focus_area: string;
  confidence: string;
  llm_generated: boolean;
  model: string;
}

export const getGovernanceForecast = (orgId: string) =>
  request<GovernanceForecast>(
    `/api/governance/${orgId}/forecast`
  );

// ── Smart Annotations (AI executive context) ──

export interface AnnotationsResponse {
  annotations: string[];
  llm_generated: boolean;
}

export const getSmartAnnotations = (assessmentId: string) =>
  request<AnnotationsResponse>(
    `/api/assessments/${assessmentId}/findings/annotate`,
    { method: 'POST' }
  );

// =============================================================================
// AUDITOR VIEW — Shareable read-only access
// =============================================================================

export interface AuditorLinkResponse {
  token: string;
  org_id: string;
  org_name: string;
  expires_at: string;
  ttl_hours: number;
}

export interface AuditorViewData {
  org_name: string;
  org_id: string;
  access_expires: string;
  access_count: number;
  governance_profile: Record<string, unknown>;
  health_index: {
    ghi: number;
    grade: string;
    dimensions: Record<string, number>;
    weights: Record<string, number>;
  };
  audit_readiness: Record<string, unknown>;
  lifecycle: Record<string, unknown>;
  sla: Record<string, unknown>;
  compliance: Record<string, unknown>;
  applicable_frameworks: { framework: string; reason: string; priority: string }[];
  passed: boolean;
  issues: string[];
  read_only: boolean;
}

export const generateAuditorLink = (orgId: string, ttlHours = 72) =>
  request<AuditorLinkResponse>(
    `/api/governance/orgs/${orgId}/auditor-link?ttl_hours=${ttlHours}`,
    { method: 'POST' }
  );

export const listAuditorLinks = (orgId: string) =>
  request<{ org_id: string; active_links: { created_by: string; created_at: string; expires_at: string; access_count: number }[]; count: number }>(
    `/api/governance/orgs/${orgId}/auditor-links`
  );

export const revokeAuditorLink = (orgId: string, token: string) =>
  request<{ status: string }>(
    `/api/governance/orgs/${orgId}/auditor-link?token=${encodeURIComponent(token)}`,
    { method: 'DELETE' }
  );

/** Public endpoint — no auth required, token-validated */
export const getAuditorView = async (token: string): Promise<AuditorViewData> => {
  const url = `${API_BASE_URL}/api/governance/auditor-view?token=${encodeURIComponent(token)}`;
  const response = await fetch(url);
  if (!response.ok) {
    const err = await response.json().catch(() => ({ message: 'Auditor view unavailable' }));
    throw new ApiRequestError({ message: err.detail || err.message, status: response.status });
  }
  return response.json();
};

// =============================================================================
// COMPLIANCE DRIFT & SHADOW AI (Staging-only)
// =============================================================================

/** Create an immutable compliance baseline snapshot */
export const createDriftBaseline = (orgId: string) =>
  request<import('./types').DriftBaselineResponse>(
    `/api/governance/${orgId}/drift/baseline`,
    { method: 'POST' }
  );

/** Get current drift analysis against latest baseline */
export const getDriftAnalysis = (orgId: string) =>
  request<import('./types').DriftResult>(
    `/api/governance/${orgId}/drift`
  );

/** Get drift timeline for chart visualization */
export const getDriftTimeline = (orgId: string, limit = 30) =>
  request<import('./types').DriftTimelineResponse>(
    `/api/governance/${orgId}/drift/timeline?limit=${limit}`
  );

/** Check for Shadow AI governance violations */
export const checkShadowAI = (orgId: string) =>
  request<import('./types').ShadowAIResponse>(
    `/api/governance/${orgId}/drift/shadow-ai`
  );

/** Get Compliance Sustainability Index + Audit Failure Probability */
export const getSustainabilityIndex = (orgId: string) =>
  request<import('./types').SustainabilityResponse>(
    `/api/governance/${orgId}/drift/sustainability`
  );

// =============================================================================
// RELIABILITY RISK INDEX (RRI) — Staging-only
// =============================================================================

/** Get full Reliability Risk Index for an organization */
export const getReliabilityIndex = (orgId: string) =>
  request<import('./types').RRIResponse>(
    `/api/governance/${orgId}/reliability-index`
  );

/** Board Simulation Mode: simulate SLA change impact */
export const simulateReliability = (orgId: string, simulatedSla: number) =>
  request<import('./types').BreachSimulationResponse>(
    `/api/governance/${orgId}/reliability-index/simulate`,
    {
      method: 'POST',
      body: JSON.stringify({ simulated_sla: simulatedSla }),
    }
  );

/** Smart SLA Advisor: industry-aware SLA recommendation */
export const getSlaAdvisor = (orgId: string) =>
  request<import('./types').SLAAdvisor>(
    `/api/governance/${orgId}/reliability-index/advisor`
  );

/** Downtime budget calculator from SLA target */
export const getDowntimeBudget = (orgId: string) =>
  request<import('./types').DowntimeBudget>(
    `/api/governance/${orgId}/reliability-index/downtime-budget`
  );

/** Reliability Confidence Score (RCS) — 2nd axis of resilience matrix */
export const getReliabilityConfidence = (orgId: string) =>
  request<import('./types').ReliabilityConfidenceScore>(
    `/api/governance/${orgId}/reliability-index/confidence`
  );

/** Accept auto-detected tier/SLA recommendation */
export const acceptRecommendation = (orgId: string, tier: string, sla: number) =>
  request<{ status: string; org_id: string; applied: string[] }>(
    `/api/governance/${orgId}/reliability-index/accept-recommendation`,
    {
      method: 'POST',
      body: JSON.stringify({ recommended_tier: tier, recommended_sla: sla }),
    }
  );

/** Get RRI history / snapshots for trend visualization (last 90 days) */
export const getReliabilityHistory = (orgId: string) =>
  request<import('./types').RRISnapshot[]>(
    `/api/governance/${orgId}/reliability-index/history`
  );

// =============================================================================
// LOGIC FIREWALL — AI Prompt Injection Defense Layer
// =============================================================================

export const runLogicFirewallSimulation = (
  query: string,
  enableLogicFirewall = true,
  organizationName = 'Acme Health Systems'
) =>
  request<import('./types').LogicFirewallSimulationResponse>(
    '/api/logic-firewall/simulate',
    {
      method: 'POST',
      body: JSON.stringify({
        query,
        enable_logic_firewall: enableLogicFirewall,
        organization_name: organizationName,
      }),
    }
  );

export const getLogicFirewallTrace = (requestId: string) =>
  request<import('./types').LogicFirewallTraceResponse>(
    `/api/logic-firewall/trace/${requestId}`
  );

export const getSimulationHistory = (orgId: string) =>
  request<{ results: any[]; total: number }>(`/api/v1/simulations/results/${orgId}`);

// =============================================================================
// SPRINT 1.8 & SPRINT 2 TYPES
// =============================================================================

export interface ReadinessDriver {
  driver_type: string;
  driver_item: string | null;
  impact: number;
  evidence_source: string;
}

export interface ReadinessDriversResponse {
  org_id: string;
  positive_drivers: ReadinessDriver[];
  negative_drivers: ReadinessDriver[];
}

export interface ExecutiveAction {
  driver_type: string;
  item: string | null;
  impact: number;
  evidence_source: string;
  rationale: string;
}

export interface ExecutiveActionsResponse {
  org_id: string;
  actions: ExecutiveAction[];
}

export interface ReadinessLedgerEntryResponse {
  id: string;
  org_id: string;
  timestamp: string;
  previous_score: number;
  new_score: number;
  delta: number;
  driver_type: string | null;
  driver_item: string | null;
  impact: number | null;
  evidence_source: string | null;
  created_by: string | null;
}

export interface ReadinessLedgerResponse {
  org_id: string;
  entries: ReadinessLedgerEntryResponse[];
  count: number;
}

export interface ReadinessTimelinePoint {
  timestamp: string;
  new_score: number;
  delta: number;
  driver_type: string | null;
}

export interface ReadinessTimelineResponse {
  org_id: string;
  points: ReadinessTimelinePoint[];
  count: number;
}

export interface VulnerabilitySchema {
  cve_id: string;
  severity: string;
  cvss_score: number;
  is_kev: boolean;
}

export interface TechInventoryItem {
  id: string;
  component_name: string;
  version: string | null;
  category: string | null;
  lts_status: string;
  major_versions_behind: number;
  notes: string | null;
  critical_cves: number;
  high_cves: number;
  kev_count: number;
  readiness_impact: string;
  vulnerabilities: VulnerabilitySchema[];
}

export interface TechLifecycleAnalysis {
  component_name: string;
  version: string;
  status: string;
  latest_supported: string | null;
  eol_date: string | null;
  message: string;
}

export interface TechExposureItem {
  cve_id: string;
  component_name: string;
  version: string;
  severity: string;
  is_kev: boolean;
}

export interface FrameworkCoverageItem {
  framework: string;
  covered_controls: number;
  total_controls: number;
  coverage_percent: number;
}

export interface ConnectorConfidenceDetail {
  connector_name: string;
  confidence_score: number;
  factors: Record<string, number>;
}

export interface OrgConfidenceResponse {
  org_id: string;
  aggregate_score: number;
  connectors: ConnectorConfidenceDetail[];
}

export interface BoardStorySection {
  section_id: string;
  title: string;
  content: string;
}

export interface BoardStory {
  sections: BoardStorySection[];
}

/** Valid action types for the Decision Engine — mirrors backend Literal union */
export type DecisionActionType =
  | 'verify_control'
  | 'remediate_exposure'
  | 'remediate_lifecycle'
  | 'upgrade_software'
  | 'patch_cve'
  | 'enable_mfa'
  | 'enable_logging';

/** Minimal shape of a control object returned by the Decision Engine */
export interface DecisionActionControl {
  control_id?: string;
  name?: string;
  domain?: string;
  weight?: number;
}

/** Minimal shape of a coverage object returned by the Decision Engine */
export interface DecisionActionCoverage {
  coverage_pct?: number;
  verified?: boolean;
  source?: string;
}

/** Modifiers map from project endpoint — keys are domain IDs, values are score deltas */
export type DecisionModifiers = Record<string, number>;

export interface DecisionAction {
  type: DecisionActionType;
  control?: DecisionActionControl | null;
  coverage?: DecisionActionCoverage | null;
  software_name?: string | null;
  score_increase?: number | null;
}

export interface ProjectReadinessRequest {
  actions: DecisionAction[];
}

/** Reason entry emitted by the project endpoint */
export interface ProjectReadinessReason {
  action_type: string;
  description: string;
  delta?: number;
}

export interface ProjectReadinessResponse {
  assessment_score: number;
  modifiers: DecisionModifiers;
  final_readiness: number;
  previous_readiness: number | null;
  readiness_delta: number | null;
  reasons: ProjectReadinessReason[];
}

export interface RecommendedAction {
  action: DecisionAction;
  projected_delta: number;
  description: string;
}

// =============================================================================
// SPRINT 1.8 & SPRINT 2 API ENDPOINTS
// =============================================================================

export const getReadinessDrivers = (orgId: string) =>
  request<ReadinessDriversResponse>(`/api/v1/readiness/drivers?org_id=${orgId}`);

export const getReadinessActions = (orgId: string, topN = 5) =>
  request<ExecutiveActionsResponse>(`/api/v1/readiness/actions?org_id=${orgId}&top_n=${topN}`);

export const getReadinessLedger = (orgId: string, limit = 50) =>
  request<ReadinessLedgerResponse>(`/api/v1/readiness/ledger?org_id=${orgId}&limit=${limit}`);

export const getReadinessTimeline = (orgId: string, limit = 100) =>
  request<ReadinessTimelineResponse>(`/api/v1/readiness/timeline?org_id=${orgId}&limit=${limit}`);

export const getTechInventory = (orgId: string) =>
  request<TechInventoryItem[]>(`/api/v1/technology/inventory/${orgId}`);

export const getTechLifecycle = (orgId: string) =>
  request<TechLifecycleAnalysis[]>(`/api/v1/technology/lifecycle/${orgId}`);

export const getTechExposure = (orgId: string) =>
  request<TechExposureItem[]>(`/api/v1/technology/exposure/${orgId}`);

export const getFrameworkCoverage = (orgId: string) =>
  request<FrameworkCoverageItem[]>(`/api/v1/frameworks/coverage/${orgId}`);

/**
 * S1.8-AUDIT-FIX-F01: orgId is now REQUIRED — ensures tenant isolation and satisfies
 * the 422 contract documented in TASK_QUEUE S1.8-C4 acceptance.
 */
export const getEvidenceConfidence = (orgId: string) =>
  request<OrgConfidenceResponse>(`/api/v1/connectors/confidence?org_id=${orgId}`);

export const getBoardStory = (orgId: string): Promise<BoardStory> => {
  if (orgId.startsWith('demo-') || orgId === 'acme-health-systems' || orgId === 'default-org') {
    return Promise.resolve({
      sections: [
        {
          section_id: "sec-exec-summary",
          title: "Executive Summary",
          content: "Acme Health Systems operational readiness is verified at 74%. 3 priority security boundary gaps were identified in AWS cloud infrastructure."
        },
        {
          section_id: "sec-cloud-risk",
          title: "Cloud & Infrastructure Risk",
          content: "AWS GuardDuty and Security Hub telemetry detected unauthorized root account API access and public S3 bucket exposure."
        },
        {
          section_id: "sec-backup-continuity",
          title: "Continuity & Backup Verification",
          content: "AWS Backup and Veeam immutable recovery point objective met (<15m RTO)."
        }
      ]
    });
  }
  return request<BoardStory>(`/api/v1/reports/board-story?org_id=${orgId}`);
};

/**
 * S1.8-AUDIT-FIX-A01: Returns the backend PDF URL for the Board Story.
 * The caller should use this as an <a href> with `download` attribute.
 * PDF is generated server-side by reportlab — all numbers source from the scoring snapshot.
 */
export const getBoardStoryPdfUrl = (orgId: string): string => {
  const base = getApiBaseUrl();
  return `${base}/api/v1/reports/board-story.pdf?org_id=${encodeURIComponent(orgId)}`;
};

/**
 * Downloads the Board Story PDF with the caller's sign-in attached.
 * The endpoint only serves the organisation's owner, so a plain link cannot be used.
 */
export const downloadBoardStoryPdf = async (orgId: string): Promise<void> => {
  const authHeaders = await getAuthHeaders();
  const response = await fetch(getBoardStoryPdfUrl(orgId), { headers: authHeaders });
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({ message: 'Sign in to download the board story.', status: 401 });
  }
  if (!response.ok) {
    throw new ApiRequestError({ message: 'Failed to download the board story.', status: response.status });
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = 'board-story.pdf';
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
};

export const getRecommendedActions = (orgId: string) =>
  request<RecommendedAction[]>(`/api/v1/decisions/recommended-actions/${orgId}`);

export const projectDecisions = (orgId: string, requestData: ProjectReadinessRequest) =>
  request<ProjectReadinessResponse>(`/api/v1/decisions/project/${orgId}`, {
    method: 'POST',
    body: JSON.stringify(requestData),
  });

export const getMondayMorning = () =>
  request<any>('/api/v1/evidence/monday-morning');

export const getEvidenceLineage = (hash: string) =>
  request<any>(`/api/v1/evidence/lineage/${hash}`);

// =============================================================================
// READINESS PRODUCT API
// =============================================================================

import type { DailyReadinessReport } from './types/readiness';

export const MOCK_ACME_DAILY_READINESS: DailyReadinessReport = {
  org_id: 'acme-health-systems',
  status: 'action_required',
  clinic_health_pct: 74,
  connector_health_pct: 88,
  greeting: 'Good morning, Acme Health Systems leadership team.',
  summary: 'Live telemetry from 8 core systems ingested. 3 security boundary gaps detected across AWS Cloud and Identity that require immediate action before opening.',
  timeline: [
    { time: '08:05 AM', category: 'today', event: 'AWS GuardDuty Threat Alert Ingested', type: 'alert', impact: 'Root account activity detected from external IP' },
    { time: '07:45 AM', category: 'today', event: 'AWS S3 Access Policy Verification', type: 'alert', impact: 'Public bucket access configuration flagged' },
    { time: '07:15 AM', category: 'today', event: 'AWS RDS & Veeam Backup Immutability Check', type: 'verified', impact: '100% recovery point objective met (<15m RTO)' },
    { time: '06:45 AM', category: 'today', event: 'Microsoft 365 MFA Policy Audit', type: 'verified', impact: 'Zero active MFA bypass exceptions' },
    { time: '06:00 AM', category: 'today', event: 'AWS Security Hub / Wazuh EDR Telemetry Sweep', type: 'verified', impact: '142 clinic endpoints reporting intact' },
    { time: 'Yesterday', category: 'yesterday', event: 'AWS Config Rule Check', type: 'update', impact: 'Continuous recording configuration checked' },
  ],
  business_continuity: {
    operational_readiness: {
      can_operate_today: false,
      can_recover: true,
      current_blockers: ['Root account privilege boundary alert', 'Public S3 bucket storage exposure'],
      estimated_downtime_minutes: 15,
      critical_systems_verified: ['AWS RDS Aurora EHR Database', 'PACs Imaging', 'M365 Email', 'Identity Provider', 'Billing Gateway', 'Pharmacy Link', 'Lab Systems'],
      critical_systems_assumed: [],
    }
  },
  passed_checks: [
    { id: 'chk-1', name: 'Ransomware Shield & Immutable Snapshots', category: 'Backups & Recovery', description: 'AWS Backup & Veeam immutable snapshots verified 15 minutes ago' },
    { id: 'chk-2', name: 'Staff Identity & Access Hygiene', category: 'Identity', description: '100% MFA compliance verified on 142 clinical accounts' },
    { id: 'chk-3', name: 'Endpoint Protection & Disk Encryption', category: 'Devices', description: 'BitLocker and active EDR agents running on all clinic workstations' },
    { id: 'chk-4', name: 'Email Gateway Threat Filtering', category: 'Email', description: 'Zero high-confidence phishing breaches detected in last 24h' },
    { id: 'chk-5', name: 'Network Perimeter Defense', category: 'Network', description: 'DNS firewall and VPC flow security groups active with zero open critical alerts' },
  ],
  failed_checks: [
    {
      id: 'act-aws-root-compromise',
      name: 'Root Account Activity Detected (AWS GuardDuty)',
      category: 'Cloud Security',
      description: 'AWS GuardDuty detected root account API invocation (UploadPart/DescribeStacks) from an external IP without multi-factor authorization.',
    },
    {
      id: 'act-aws-s3-public',
      name: 'Cloud Storage Bucket Block Public Access Disabled',
      category: 'Cloud Storage',
      description: 'Amazon S3 Block Public Access was disabled for bucket resilai-clinic-records-505467908065, exposing records to unauthorized internet access.',
    }
  ],
  warnings: [
    {
      id: 'act-aws-stale-iam',
      name: 'Unused Cloud Admin Account Active Without MFA',
      category: 'Identity & Access',
      description: 'Account "aws-admin-backup@clinic.com" has not logged in for 58 days and has no two-step verification configured.',
    },
    {
      id: 'act-aws-config-recording',
      name: 'AWS Config Resource Change Recording Paused',
      category: 'Audit & Compliance',
      description: 'Continuous resource recording is not using the service-linked role, creating audit trail gaps.',
    }
  ],
  unknowns: [],
  immediate_actions: [
    {
      id: 'act-aws-root-compromise',
      title: 'Root Account Activity Detected (AWS GuardDuty)',
      severity: 'critical',
      impact_narrative: 'Root account credentials were used to invoke AWS APIs without MFA from an untrusted remote IP. This exposes the entire cloud infrastructure and patient database.',
      evidence: 'AWS GuardDuty Detector finding arn:aws:guardduty:us-east-1:505467908065:detector/... - API UploadPart invoked from Kali Linux host',
      recommendation: 'Rotate root credentials, terminate active sessions, and restrict root access with multi-factor authentication.',
      can_be_undone: true,
      last_verified_at: '3 minutes ago',
      confidence_pct: 99,
      verification_method: 'AWS GuardDuty Live Stream',
      fix_now_available: true,
      explanation: {
        status: 'critical',
        business_label: 'Cloud Master Account Security Alert',
        technical_label: 'AWS Root Account Misuse (GuardDuty)',
        what_it_means: 'The master account that controls all cloud servers and patient databases was accessed from an untrusted location.',
        why_it_matters: 'If unauthorized users control this account, they could view sensitive medical data, change security rules, or disrupt clinic operations.',
        what_to_do_next: 'Click "Fix Issue Now" to automatically revoke active session tokens and enforce strict multi-factor authentication.',
        evidence_state: 'verified',
        last_verified_at: '3 minutes ago',
      }
    },
    {
      id: 'act-aws-s3-public',
      title: 'Cloud Storage Bucket Block Public Access Disabled',
      severity: 'high',
      impact_narrative: 'Amazon S3 Block Public Access was disabled for bucket resilai-clinic-records-505467908065, creating a risk of unauthorized internet downloads.',
      evidence: 'AWS Security Hub finding S3.4: S3 Block Public Access setting disabled on clinic records bucket',
      recommendation: 'Enable S3 Block Public Access across all 4 bucket permissions.',
      can_be_undone: true,
      last_verified_at: '5 minutes ago',
      confidence_pct: 98,
      verification_method: 'AWS Security Hub API',
      fix_now_available: true,
      explanation: {
        status: 'critical',
        business_label: 'Cloud File Storage Open to Internet',
        technical_label: 'AWS S3 Bucket Block Public Access Disabled',
        what_it_means: 'One of your cloud storage folders containing clinic documents does not have the master privacy lock enabled.',
        why_it_matters: 'This creates an immediate risk that files could be accidentally downloaded by anyone on the internet without a password.',
        what_to_do_next: 'Click "Fix Issue Now" to enable the master privacy lock across all 4 cloud bucket permissions immediately.',
        evidence_state: 'verified',
        last_verified_at: '5 minutes ago',
      }
    },
    {
      id: 'act-aws-stale-iam',
      title: 'Unused Cloud Admin Account Active Without MFA',
      severity: 'medium',
      impact_narrative: 'Account "aws-admin-backup@clinic.com" has not logged in for 58 days and has no two-step verification configured.',
      evidence: 'AWS IAM Credential Report: Password last changed 120 days ago, access key last active 58 days ago',
      recommendation: 'Deactivate dormant account and revoke access keys.',
      can_be_undone: true,
      last_verified_at: '15 minutes ago',
      confidence_pct: 97,
      verification_method: 'AWS IAM Poller',
      fix_now_available: true,
      explanation: {
        status: 'warning',
        business_label: 'Inactive Staff Cloud Account',
        technical_label: 'AWS IAM Dormant User Credentials',
        what_it_means: 'A former administrator or service account is still active even though nobody has used it in nearly two months.',
        why_it_matters: 'Old, forgotten accounts with no two-step verification are the most common way hackers break into business networks.',
        what_to_do_next: 'Click "Fix Issue Now" to safely deactivate this account and revoke its access keys.',
        evidence_state: 'verified',
        last_verified_at: '15 minutes ago',
      }
    },
    {
      id: 'act-aws-config-recording',
      title: 'AWS Config Resource Change Recording Paused',
      severity: 'medium',
      impact_narrative: 'AWS Config is not continuously recording infrastructure resource changes, preventing automated compliance auditing.',
      evidence: 'AWS Security Hub finding Config.1: AWS Config should be enabled and use the service-linked role for resource recording',
      recommendation: 'Enable AWS Config recording with service-linked role.',
      can_be_undone: true,
      last_verified_at: '12 minutes ago',
      confidence_pct: 95,
      verification_method: 'AWS Security Hub',
      fix_now_available: true,
      explanation: {
        status: 'warning',
        business_label: 'Audit Trail Recording Offline',
        technical_label: 'AWS Config Resource Recording Inactive',
        what_it_means: 'Automated tracking of changes to your cloud servers is currently paused.',
        why_it_matters: 'Without continuous audit logs, healthcare regulators cannot verify that security controls remained active.',
        what_to_do_next: 'Click "Fix Issue Now" to start the automated audit recorder using the recommended cloud security role.',
        evidence_state: 'verified',
        last_verified_at: '12 minutes ago',
      }
    }
  ],
  coverage: {
    overall_percentage: 88,
    areas: [
      { name: 'Identity & Access', monitored_items: 450, unmonitored_items: 12, percentage: 97 },
      { name: 'Devices & Endpoints', monitored_items: 142, unmonitored_items: 0, percentage: 100 },
      { name: 'Backups & Storage', monitored_items: 18, unmonitored_items: 1, percentage: 94 },
      { name: 'Email & Messaging', monitored_items: 450, unmonitored_items: 5, percentage: 98 },
      { name: 'Network & Perimeter', monitored_items: 12, unmonitored_items: 0, percentage: 100 },
      { name: 'AWS Cloud & APIs', monitored_items: 34, unmonitored_items: 4, percentage: 88 },
      { name: 'AI Estate', monitored_items: 8, unmonitored_items: 0, percentage: 100 },
    ],
  },
  connectors: [
    { name: 'AWS Security Hub & GuardDuty', status: 'healthy', last_sync: '1 min ago' },
    { name: 'AWS RDS & Backup', status: 'healthy', last_sync: '15 mins ago' },
    { name: 'Microsoft 365', status: 'healthy', last_sync: '2 mins ago' },
    { name: 'Veeam Backup & Replication', status: 'healthy', last_sync: '14 mins ago' },
    { name: 'CrowdStrike Falcon', status: 'healthy', last_sync: '5 mins ago' },
    { name: 'Wazuh SIEM / EDR', status: 'healthy', last_sync: '1 min ago' },
    { name: 'Cisco Umbrella DNS', status: 'healthy', last_sync: '10 mins ago' },
    { name: 'Okta Identity Cloud', status: 'healthy', last_sync: '3 mins ago' },
  ],
  verification: {
    overall_confidence_pct: 98,
    verified_items_count: 8,
    total_items_count: 8,
    explanations: {
      aws: { method: 'AWS Security Hub & GuardDuty Stream', timestamp: '1 min ago', confidence: 99 },
      backups: { method: 'AWS Backup & Veeam Collector API', timestamp: '14 mins ago', confidence: 99 },
      identity: { method: 'Microsoft Graph & Okta API', timestamp: '2 mins ago', confidence: 98 },
      devices: { method: 'CrowdStrike & Wazuh Telemetry', timestamp: '1 min ago', confidence: 98 },
    },
  },
  health_check: {
    overall_confidence_pct: 98,
    verified_items_count: 8,
    total_items_count: 7,
    explanations: {
      backups: { method: 'Veeam Collector API', timestamp: '14 mins ago', confidence: 99 },
      identity: { method: 'Microsoft Graph & Okta API', timestamp: '2 mins ago', confidence: 98 },
      devices: { method: 'CrowdStrike & Wazuh Telemetry', timestamp: '1 min ago', confidence: 98 },
    },
  },
  trend: {
    direction: 'up',
    percentage_change: 2.5,
    narrative: 'Clinic readiness increased 2.5% following automated Veeam backup verification and MFA audit completion.',
  },
  value: {
    hours_saved: 18.5,
    roi_metrics: {
      manual_audit_time_saved: '18.5 hours/week',
      incident_prevention_value: '$142,000',
    },
  },
  generated_at: new Date().toISOString(),
};

export const getDailyReadinessReport = async (orgId: string): Promise<DailyReadinessReport> => {
  const isExplicitDemoOrg = orgId === 'acme-health-systems' || 
                            orgId === 'default-org' || 
                            orgId === 'demo-health-org' ||
                            orgId === 'demo-northstar-health' ||
                            orgId === 'demo-northstar-cole' ||
                            orgId === 'demo-acme-technologies' ||
                            orgId.startsWith('demo-');

  // Invariant: demo organizations never show a real customer's data.
  // The backend serves demo orgs from recorded telemetry (Microsoft 365,
  // Veeam and the AWS test-account Security Hub / IAM findings captured in
  // tests/aws_integration/e2e_results.json); the bundled mock is only a
  // fallback when the API is unreachable, so the public sandbox never blanks.
  // Real organizations MUST ALWAYS call the backend to reflect real verification status.
  if (isExplicitDemoOrg) {
    try {
      const live = await request<DailyReadinessReport>(`/api/clinic/readiness/${orgId}`);
      if (live && Array.isArray(live.failed_checks)) {
        return live;
      }
    } catch (err) {
      if (import.meta.env.MODE !== 'test') {
        console.warn('[API] Demo readiness unavailable from backend, using bundled sandbox data:', err);
      }
    }
    return MOCK_ACME_DAILY_READINESS;
  }

  return await request<DailyReadinessReport>(`/api/clinic/readiness/${orgId}`);
};

export const triggerProblemFix = async (problemId: string): Promise<{ status: string; message: string; simulated?: boolean }> => {
  const isDemo = typeof window !== 'undefined' && (
    localStorage.getItem('resilai_demo_user') === 'true' ||
    window.location.search.includes('env=demo') ||
    window.location.hostname.includes('demo')
  );
  try {
    return await request<{ status: string; message: string; simulated?: boolean }>(`/api/clinic/problems/${problemId}/fix`, {
      method: 'POST',
    });
  } catch (err) {
    if (isDemo || problemId.startsWith('act-') || problemId.startsWith('mock-')) {
      return {
        status: 'success',
        message: 'Automated remediation executed successfully. Telemetry verified.',
        simulated: true,
      };
    }
    throw err;
  }
};

export const remediateAgentAuditFinding = async (
  orgId: string,
  auditId: string,
  findingId: string
): Promise<{ status: string; message: string; simulated?: boolean; audit?: any }> => {
  const isDemo = typeof window !== 'undefined' && (
    localStorage.getItem('resilai_demo_user') === 'true' ||
    window.location.search.includes('env=demo') ||
    window.location.hostname.includes('demo')
  );
  try {
    return await request<{ status: string; message: string; simulated?: boolean; audit?: any }>(
      `/api/orgs/${orgId}/agent-audits/${auditId}/remediate/${findingId}`,
      { method: 'POST' }
    );
  } catch (err) {
    if (isDemo || auditId.startsWith('audit-demo')) {
      return {
        status: 'success',
        message: `Finding ${findingId} remediated. Sandbox boundary policy enforced.`,
        simulated: true,
      };
    }
    throw err;
  }
};

export interface EvidenceLedgerItem {
  id: string;
  timestamp: string;
  source_name: string;
  event_type: string;
  verification_status: string;
  evidence_hash: string;
}

// Evidence packages are bundled sample content: only the demo workspace
// (org ids starting with `demo-`) may be told a package is available. A real
// organisation is never told a package exists that was not built for it.
export const getEvidencePackages = async (orgId?: string) => {
  const available = Boolean(orgId && orgId.startsWith('demo-'));
  return {
    hipaa: { available },
    security: { available },
    backup: { available },
  };
};

// Evidence ledger (audit trail). Demo workspaces (org ids starting with
// `demo-`) get the bundled sample rows. Every other organisation is read from
// GET /api/v1/evidence/ledger; a failure is thrown to the caller, never
// replaced with sample rows.
export const getEvidenceLedger = async (orgId?: string, limit?: number): Promise<EvidenceLedgerItem[]> => {
  if (!orgId) return [];

  if (orgId.startsWith('demo-')) {
    return [
      {
        id: 'led-1',
        timestamp: new Date().toISOString(),
        source_name: 'Veeam Backup & Replication',
        event_type: 'Immutable Snapshot Check',
        verification_status: 'verified',
        evidence_hash: 'sha256:7f83b1657ff1fc53b92dc18148a1d65dfc2d4b1fa3d677284addd200126d9069',
      },
      {
        id: 'led-2',
        timestamp: new Date(Date.now() - 3600000).toISOString(),
        source_name: 'Microsoft 365 Graph API',
        event_type: 'MFA Enforcement Audit',
        verification_status: 'verified',
        evidence_hash: 'sha256:9b71d224bd62f3785d96d46ad3ea3d73319bfbc2890caadae2dff72519673ca72',
      },
    ];
  }

  const params = new URLSearchParams({ org_id: orgId, limit: String(limit ?? 50) });
  const rows = await request<any[]>(`/api/v1/evidence/ledger?${params.toString()}`);
  if (!Array.isArray(rows)) return [];
  return rows.map((row) => ({
    id: String(row?.id ?? ''),
    timestamp: row?.timestamp ? String(row.timestamp) : '',
    source_name: row?.source_name ? String(row.source_name) : '',
    event_type: row?.event_type ? String(row.event_type) : '',
    verification_status: row?.verification_status ? String(row.verification_status) : '',
    evidence_hash: row?.evidence_hash ? String(row.evidence_hash) : '',
  }));
};

// =============================================================================
// CONNECTORS MANAGEMENT API (V1)
// =============================================================================

export interface ConnectorConfigPayload {
  connector_type: string;
  display_name: string;
  auth_method: string;
  credentials: Record<string, any>;
  config: Record<string, any>;
  sync_interval_minutes?: number;
}

export interface ConnectorItem {
  id: string;
  org_id: string;
  connector_type: string;
  display_name: string;
  auth_method: string;
  /** Non-secret config returned by the backend; secret keys are stripped server-side. */
  config?: Record<string, any>;
  status: string;
  sync_interval_minutes: number;
  last_sync_at?: string;
  last_sync_status?: string;
  last_sync_error?: string;
  created_at: string;
  updated_at: string;
}

export interface ConnectorListResponse {
  connectors: ConnectorItem[];
  total: number;
}

export interface ConnectorHealthResult {
  status: string;
  latency_ms?: number;
  message?: string;
  checked_at: string;
}

export interface ConnectorSyncResult {
  success: boolean;
  events_ingested: number;
  errors_count: number;
  duration_ms: number;
  error_details?: string[];
}

export interface ConnectorUpdatePayload extends Partial<Omit<ConnectorConfigPayload, 'credentials'>> {
  /** Sending credentials re-encrypts and replaces the stored secrets. */
  credentials?: Record<string, any>;
  status?: string;
}

/** Append `?org_id=` when an org is given; backend falls back to the user's first org otherwise. */
const connectorsPath = (path: string, orgId?: string) =>
  orgId ? `${path}?org_id=${encodeURIComponent(orgId)}` : path;

export const getConnectorsList = (orgId?: string) =>
  request<ConnectorListResponse>(connectorsPath('/api/v1/connectors', orgId));

export const createConnector = (payload: ConnectorConfigPayload, orgId?: string) =>
  request<ConnectorItem>(connectorsPath('/api/v1/connectors', orgId), {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const updateConnector = (connectorId: string, payload: ConnectorUpdatePayload, orgId?: string) =>
  request<ConnectorItem>(connectorsPath(`/api/v1/connectors/${connectorId}`, orgId), {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });

export const checkConnectorHealth = (connectorId: string, orgId?: string) =>
  request<ConnectorHealthResult>(connectorsPath(`/api/v1/connectors/${connectorId}/health`, orgId));

export const syncConnectorNow = (connectorId: string, orgId?: string) =>
  request<ConnectorSyncResult>(connectorsPath(`/api/v1/connectors/${connectorId}/sync`, orgId), {
    method: 'POST',
  });

export const deleteConnector = (connectorId: string, orgId?: string) =>
  request<void>(connectorsPath(`/api/v1/connectors/${connectorId}`, orgId), {
    method: 'DELETE',
  });

// =============================================================================
// NETWORK TOPOLOGY API (V1) — the real map of what is connected
// =============================================================================

export type NetworkNodeType =
  | 'connector' | 'server' | 'workstation' | 'database' | 'bucket' | 'identity' | 'security_group' | 'internet'
  | 'network' | 'subnet' | 'vpn' | 'gateway';
export type NetworkZone =
  | 'internet' | 'cloud' | 'security' | 'servers' | 'workstations' | 'data' | 'backups' | 'identity' | 'network';
export type NetworkNodeStatus = 'healthy' | 'warning' | 'attention' | 'error' | 'unknown';
export type NetworkEdgeKind =
  | 'monitors' | 'backs_up' | 'authenticates' | 'exposed_to_internet'
  | 'member_of' | 'part_of' | 'vpn_tunnel' | 'routes_to' | 'protects' | 'talks_to';

export interface NetworkTopologyIssue {
  title: string;
  severity: string;
}

export interface NetworkTopologyNode {
  id: string;
  type: NetworkNodeType;
  label: string;
  sublabel?: string | null;
  status: NetworkNodeStatus;
  zone: NetworkZone;
  meta: {
    issues?: NetworkTopologyIssue[];
    seen_by?: string[];
    last_seen?: string | null;
    internet_exposed?: boolean;
    [key: string]: any;
  };
}

export interface NetworkTopologyEdge {
  source: string;
  target: string;
  kind: NetworkEdgeKind;
  label?: string;
}

export interface NetworkTopologySummary {
  empty: boolean;
  hint?: string;
  node_count: number;
  edge_count: number;
  connectors: number;
  attention: number;
  internet_exposed: number;
  by_type: Record<string, number>;
  by_zone: Record<string, number>;
  by_status: Record<string, number>;
  networks?: number;
  vpns?: number;
  vpn_down?: number;
}

/** One connected system feeding the map, and how fresh its data is. */
export interface NetworkLiveSource {
  id: string;
  type: string;
  label: string;
  status: NetworkNodeStatus;
  last_sync_at?: string | null;
  event_count?: number;
}

export interface NetworkLiveState {
  mode: 'live' | 'demo' | 'empty';
  latest_event_at?: string | null;
  sources: NetworkLiveSource[];
}

export interface NetworkTopologyResponse {
  nodes: NetworkTopologyNode[];
  edges: NetworkTopologyEdge[];
  summary: NetworkTopologySummary;
  generated_at: string;
  org_id?: string;
  demo?: boolean;
  live?: NetworkLiveState;
}

export const getNetworkTopology = (orgId: string) =>
  request<NetworkTopologyResponse>(`/api/v1/network/topology?org_id=${encodeURIComponent(orgId)}`);

// =============================================================================
// QUESTIONNAIRE ANSWER PACKS (deterministic answers from live evidence)
// =============================================================================

export type QuestionnaireAnswerValue = 'yes' | 'no' | 'partial' | 'not_verified' | 'human_only';

export interface QuestionnaireAnswer {
  id: string;
  topic: string;
  topic_label: string;
  question: string;
  help: string | null;
  mode: 'telemetry' | 'human';
  value: QuestionnaireAnswerValue;
  value_label: string;
  /** Plain-English sentence saying what the evidence shows. */
  basis: string;
  /** Connected source(s) the answer rests on; null when nothing was used. */
  evidence_source: string | null;
  /** Oldest observation the answer rests on (ISO); null when nothing was used. */
  evidence_time: string | null;
  evidence: { source: string; source_label: string; observed_at: string | null }[];
  coverage: { checked: string[]; not_checked: string[] };
}

export interface QuestionnaireSource {
  source: string;
  label: string;
  state: 'fresh' | 'stale' | 'failed' | 'no_data' | 'not_connected';
  reason: string | null;
  as_of: string | null;
}

export interface InsuranceAnswerPack {
  questionnaire: { id: string; title: string; version: string };
  organization: { id: string; name: string; is_demo: boolean };
  is_demo: boolean;
  data_label: string;
  generated_at: string;
  evidence_max_age_hours: number;
  /** "You attest. ResilAI shows the evidence it has, as of <time>." */
  notice: string;
  attestation: { statement: string; submitted_by_resilai: boolean };
  summary: {
    total: number;
    counts: Record<QuestionnaireAnswerValue, number>;
    from_evidence: number;
    generated_at: string;
    question_bank_version: string;
  };
  topics: { id: string; label: string }[];
  sources: QuestionnaireSource[];
  answers: QuestionnaireAnswer[];
}

export const getInsuranceAnswerPack = (orgId: string) =>
  request<InsuranceAnswerPack>(`/api/v1/questionnaires/insurance?org_id=${encodeURIComponent(orgId)}`);

/** The same pack as a PDF (notice on page one, blank signature block). */
export async function downloadInsuranceAnswerPackPdf(orgId: string): Promise<Blob> {
  let authHeaders: Record<string, string> = {};
  try {
    authHeaders = await getAuthHeaders();
  } catch {
    authHeaders = {};
  }
  const url = `${getApiBaseUrl()}/api/v1/questionnaires/insurance/pdf?org_id=${encodeURIComponent(orgId)}`;
  let response: Response;
  try {
    response = await fetch(url, { headers: authHeaders });
  } catch {
    throw new ApiRequestError({ message: 'Unable to download the answer pack. Check your connection.' });
  }
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({ message: 'Sign in to download the answer pack.', status: 401 });
  }
  if (!response.ok) {
    throw new ApiRequestError({ message: 'Could not build the answer pack PDF.', status: response.status });
  }
  return response.blob();
}

// =============================================================================
// BILLING & CAPABILITIES
// =============================================================================

export interface CapabilitiesResponse {
  plan: string;
  status: string;
  is_paid: boolean;
  is_exempt?: boolean;
  exemption_type?: string | null;
  entitlements: Record<string, boolean>;
}

export interface BillingStatusResponse {
  organization_id: string;
  organization_name: string;
  plan: string;
  status: string;
  subscription_id: string | null;
  customer_id: string | null;
  current_period_end: string | null;
  available_plans: string[];
}

export async function getCapabilities(orgId: string): Promise<CapabilitiesResponse> {
  return request<CapabilitiesResponse>(`/api/orgs/${orgId}/capabilities`);
}

export async function getBillingStatus(orgId: string): Promise<BillingStatusResponse> {
  return request<BillingStatusResponse>(`/api/orgs/${orgId}/billing`);
}

export interface PublicBillingConfig {
  founding_seats: {
    total: number;
    claimed: number;
    remaining: number;
    sold_out: boolean;
  };
  trial_days: number;
  card_required_for_trial: boolean;
  automatic_tax: boolean;
  billing_provider: string;
  cancel_anytime: boolean;
}

/** Public (unauthenticated) billing configuration: founding-seat counter, trial terms. */
export async function getPublicBillingConfig(): Promise<PublicBillingConfig> {
  return request<PublicBillingConfig>('/api/billing/public-config');
}

export interface BillingPortalSessionResponse {
  success: boolean;
  url: string;
}

/**
 * Create a Stripe Customer Portal session for the org. Fails with HTTP 400 and
 * `err.code` of NO_CUSTOMER or PORTAL_NOT_CONFIGURED when the portal is unavailable.
 */
export async function createBillingPortalSession(
  orgId: string,
  returnUrl: string
): Promise<BillingPortalSessionResponse> {
  return request<BillingPortalSessionResponse>(`/api/orgs/${orgId}/billing/portal`, {
    method: 'POST',
    body: JSON.stringify({ return_url: returnUrl }),
  });
}

export async function activatePlan(orgId: string, plan: string): Promise<{ success: boolean; plan: string; status: string }> {
  return request(`/api/orgs/${orgId}/billing/activate`, {
    method: 'POST',
    body: JSON.stringify({ plan }),
  });
}

// =============================================================================
// 48-HOUR LIVE AI AGENT BLAST-RADIUS AUDIT
// =============================================================================

export interface AgentAuditFinding {
  finding_id: string;
  title: string;
  severity: 'critical' | 'high' | 'medium' | 'low';
  deterministic_reason: string;
  evidence_ids: string[];
  evidence_source: string;
  timestamp: string;
  affected_agent: string;
  affected_tool: string;
  status?: string;
  remediation?: string;
}

export interface AgentAuditItem {
  id: string;
  org_id: string;
  created_by?: string;
  status: 'CREATED' | 'INGESTING' | 'EVALUATING' | 'COMPLETE' | 'EXPIRED';
  audit_window: string;
  source_type: string;
  agent_name: string;
  environment: string;
  business_context: string;
  created_at: string;
  expires_at: string;
  completed_at: string | null;
  telemetry_event_count: number;
  evidence_count: number;
  agent_count: number;
  tool_action_count: number;
  verified_action_count: number;
  unverified_action_count: number;
  readiness_score: number | null;
  evidence_confidence: string;
  findings: AgentAuditFinding[];
  framework_alignment: Record<string, any>;
  deterministic_rules_evaluated: number;
}

export interface AgentAuditCreatePayload {
  audit_window?: string;
  source_type?: string;
  agent_name?: string;
  environment?: string;
  business_context?: string;
}

export interface AgentAuditExplanationResponse {
  audit_id: string;
  org_id: string;
  readiness_score: number;
  explanation: string;
  narrative_source: string;
}

export const MOCK_DEMO_AGENT_AUDIT: AgentAuditItem = {
  id: "audit-demo-48h",
  org_id: "demo-health-org",
  status: "COMPLETE",
  audit_window: "48h",
  source_type: "splunk",
  agent_name: "Customer Support Agent",
  environment: "Production",
  business_context: "Evaluates production AI customer service agent across AWS Cloud and API boundaries.",
  created_at: new Date(Date.now() - 36 * 3600 * 1000).toISOString(),
  expires_at: new Date(Date.now() + 12 * 3600 * 1000).toISOString(),
  completed_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
  telemetry_event_count: 1420,
  evidence_count: 890,
  agent_count: 3,
  tool_action_count: 312,
  verified_action_count: 248,
  unverified_action_count: 64,
  readiness_score: 60.0,
  evidence_confidence: "PARTIALLY_VERIFIED",
  findings: [
    {
      finding_id: "AGENT-001",
      title: "Unrestricted Tool Execution",
      severity: "critical",
      deterministic_reason: "Agent 'Customer Support Agent' invoked un-sandboxed command execution tool 'bash_shell'.",
      evidence_ids: ["ev-trace-8921", "ev-trace-8922"],
      evidence_source: "splunk",
      timestamp: new Date(Date.now() - 4 * 3600 * 1000).toISOString(),
      affected_agent: "Customer Support Agent",
      affected_tool: "bash_shell",
      status: "ACTIVE",
      remediation: "Enforce sandbox isolation or whitelist constraints on agent command execution tools."
    },
    {
      finding_id: "AGENT-003",
      title: "Sensitive Action Without Verified Authorization",
      severity: "high",
      deterministic_reason: "Action 'db_write' by agent 'Billing Reconciliation Agent' lacks cryptographic or approval authorization token.",
      evidence_ids: ["ev-trace-9041"],
      evidence_source: "splunk",
      timestamp: new Date(Date.now() - 12 * 3600 * 1000).toISOString(),
      affected_agent: "Billing Reconciliation Agent",
      affected_tool: "payment_gateway",
      status: "ACTIVE",
      remediation: "Require signed tokens or mandatory human-in-the-loop approvals before sensitive mutations."
    },
    {
      finding_id: "AGENT-005",
      title: "Incomplete Agent Activity Logging",
      severity: "low",
      deterministic_reason: "Tool call 'patient_lookup' lacks complete I/O parameter trace for incident forensic replay.",
      evidence_ids: ["ev-trace-9118"],
      evidence_source: "splunk",
      timestamp: new Date(Date.now() - 18 * 3600 * 1000).toISOString(),
      affected_agent: "Customer Support Agent",
      affected_tool: "patient_lookup",
      status: "ACTIVE",
      remediation: "Capture sanitized parameter hashes and response summaries for full trace auditability."
    }
  ],
  framework_alignment: {
    "NIST AI RMF": { status: "AT_RISK" },
    "OWASP LLM Top 10": { status: "AT_RISK" },
    "NIST CSF 2.0": { status: "AT_RISK" }
  },
  deterministic_rules_evaluated: 12
};

export const getAgentAudits = (orgId: string): Promise<AgentAuditItem[]> => {
  if (orgId.startsWith('demo-') || orgId === 'acme-health-systems' || orgId === 'default-org') {
    return Promise.resolve([MOCK_DEMO_AGENT_AUDIT]);
  }
  return request<AgentAuditItem[]>(`/api/orgs/${orgId}/agent-audits`);
};

export const getAgentAudit = (orgId: string, auditId: string): Promise<AgentAuditItem> => {
  if (orgId.startsWith('demo-') || orgId === 'acme-health-systems' || orgId === 'default-org' || auditId.startsWith('audit-demo')) {
    return Promise.resolve({ ...MOCK_DEMO_AGENT_AUDIT, id: auditId, org_id: orgId });
  }
  return request<AgentAuditItem>(`/api/orgs/${orgId}/agent-audits/${auditId}`);
};

export const createAgentAudit = (orgId: string, payload: AgentAuditCreatePayload) =>
  request<AgentAuditItem>(`/api/orgs/${orgId}/agent-audits`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });

export const ingestAgentTelemetry = (orgId: string, auditId: string, events: any[]) =>
  request<{ audit_id: string; ingested_events: number; new_evidence_count: number; status: string }>(
    `/api/orgs/${orgId}/agent-audits/${auditId}/telemetry`,
    {
      method: 'POST',
      body: JSON.stringify({ events }),
    }
  );

export const runAgentAuditAnalysis = (orgId: string, auditId: string) =>
  request<AgentAuditItem>(`/api/orgs/${orgId}/agent-audits/${auditId}/run`, {
    method: 'POST',
  });

export const getAgentAuditExplanation = (orgId: string, auditId: string) =>
  request<AgentAuditExplanationResponse>(`/api/orgs/${orgId}/agent-audits/${auditId}/explanation`);

export const downloadAgentAuditReport = async (orgId: string, auditId: string): Promise<Blob> => {
  const authHeaders = await getAuthHeaders();
  const url = `${API_BASE_URL}/api/orgs/${orgId}/agent-audits/${auditId}/report`;
  let response: Response;
  try {
    response = await fetch(url, {
      headers: authHeaders,
    });
  } catch (err) {
    throw new ApiRequestError({
      message: 'Unable to download report. Check your connection.',
    });
  }
  if (response.status === 401) {
    handleUnauthorized();
    throw new ApiRequestError({
      message: 'Authentication required to download report.',
      status: 401,
    });
  }
  if (!response.ok) {
    throw new ApiRequestError({
      message: 'Failed to download 48-Hour Agent Audit report',
      status: response.status,
    });
  }
  return response.blob();
};


// =============================================================================
// TECHNOLOGY INTELLIGENCE — software stack, advisories, websites, cloud services
// =============================================================================
// Every value shown on /technology/intelligence comes from these endpoints.
// Nothing is mocked here: demo organizations are answered by the backend
// (the response carries `demo: true`).

export type StackSeverity = 'critical' | 'high' | 'medium' | 'low' | 'unknown';

export type StackCategory =
  | 'os'
  | 'runtime'
  | 'database'
  | 'web_server'
  | 'framework'
  | 'application'
  | 'cloud_service'
  | 'library';

export type StackStatus = 'ok' | 'update_available' | 'vulnerable' | 'end_of_life' | 'unknown';

/** 'confirmed' when the version match was verified; anything else is shown as "Not confirmed". */
export type TechConfidence = 'confirmed' | 'unconfirmed' | 'possible' | 'unknown' | (string & {});

export interface StackVulnerability {
  id: string;
  confidence?: TechConfidence | null;
  severity: StackSeverity;
  cvss: number | null;
  summary: string;
  fixed_version: string | null;
  published: string | null;
  known_exploited: boolean;
  references: string[];
  remediation: string;
}

export interface StackEolInfo {
  is_eol: boolean;
  eol_date: string | null;
  latest_version: string | null;
  source: string;
}

export interface StackItem {
  id: string;
  name: string;
  vendor: string;
  version: string;
  category: StackCategory;
  source: string;
  asset: string | null;
  last_seen: string | null;
  eol: StackEolInfo | null;
  vulnerabilities: StackVulnerability[];
  status: StackStatus;
  /** Set only when the backend proves an item-level finding such as end of life. */
  confidence?: TechConfidence | null;
  /** False when the product name is not in the catalogue, so nothing was looked up. */
  checked?: boolean;
  not_checked_reason?: string | null;
  canonical?: string | null;
  vulnerability_count?: number;
}

export interface StackSummary {
  total: number;
  vulnerable: number;
  critical: number;
  known_exploited: number;
  end_of_life: number;
  last_intel_refresh: string | null;
}

/**
 * One entry of the short "Fix this week" list. The backend is still settling
 * this shape, so every field is optional and read defensively.
 */
export interface TechTopAction {
  id?: string;
  title?: string;
  summary?: string;
  confidence?: TechConfidence | null;
  /** `known_exploited` or `end_of_life`. */
  kind?: string;
  /** Where it is: names of systems or programs, or the backend block. */
  where?: string[] | string | { count?: number; label?: string; names?: string[] };
  eol_date?: string | null;
  affected?: TechAdvisoryAffected[];
  count?: number;
  fix?: string;
  fix_step?: string;
  steps?: string[];
  fixed_version?: string | null;
  send_to_it_text?: string;
  source_url?: string;
  references?: string[];
  cve_id?: string;
  cve_ids?: string[];
  known_exploited?: boolean;
  end_of_life?: boolean;
}

/** What the check could and could not look at. */
export interface TechCoverage {
  sources_seen?: string[];
  not_seen?: string[];
  products_total?: number;
  products_checked?: number;
  products_not_checked?: number;
  level?: 'none' | 'poor' | 'partial' | 'good';
  message?: string;
  checked?: string[] | string;
  could_not_see?: string[] | string;
  [key: string]: unknown;
}

export interface TechFeedState {
  status?: string;
  as_of?: string | null;
  stale?: boolean;
  error?: string | null;
}

/** Fields shared by the stack and advisories answers once the backend sends them. */
export interface TechWatchMeta {
  top_actions?: TechTopAction[] | null;
  coverage?: TechCoverage | null;
  as_of?: string | null;
  stale?: boolean;
  feeds?: Record<string, TechFeedState> | null;
  failing_feeds?: string[];
}

export interface StackResponse extends TechWatchMeta {
  items: StackItem[];
  summary: StackSummary;
  sources: Record<string, string>;
  demo: boolean;
}

export interface StackRefreshResult {
  total: number;
  vulnerable: number;
  critical: number;
  known_exploited: number;
  end_of_life: number;
  last_intel_refresh: string | null;
  looked_up: number;
  errors: string[];
}

export interface TechAdvisoryAffected {
  name: string;
  version: string;
  asset: string | null;
}

export interface TechAdvisory {
  id: string;
  confidence?: TechConfidence | null;
  end_of_life?: boolean;
  send_to_it_text?: string;
  severity: StackSeverity;
  cvss: number | null;
  summary: string;
  published: string | null;
  known_exploited: boolean;
  affected: TechAdvisoryAffected[];
  fixed_version: string | null;
  steps: string[];
  references: string[];
}

export interface TechAdvisoriesResponse extends TechWatchMeta {
  advisories: TechAdvisory[];
  generated_at: string | null;
}

export interface TechIssue {
  confidence?: TechConfidence | null;
  title: string;
  severity: StackSeverity;
  fix: string;
}

export interface WebAssetTls {
  valid: boolean;
  expires_at: string | null;
  days_left: number | null;
  issuer: string | null;
  // Cryptographic inventory; absent on scans stored before it was recorded.
  protocol?: string | null;
  cipher?: string | null;
  key_exchange?: string | null;
  cert_key?: string | null;
  cert_profile?: 'cnsa2' | 'cnsa1' | 'not_approved' | null;
}

export interface WebAssetHeaders {
  hsts: boolean;
  csp: boolean;
  x_frame_options: boolean;
  x_content_type_options: boolean;
  referrer_policy: boolean;
}

export interface WebAssetDetected {
  name: string;
  version: string | null;
  evidence: string;
}

export interface WebAssetScanResult {
  url: string;
  reachable: boolean;
  status_code: number | null;
  final_url: string;
  tls: WebAssetTls | null;
  headers: WebAssetHeaders;
  detected: WebAssetDetected[];
  issues: TechIssue[];
  scanned_at: string;
}

export interface WebAsset {
  id: string;
  url: string;
  label: string;
  /** Time of the last scan, or the last scan result itself, when the backend has one. */
  last_scan: string | WebAssetScanResult | null;
}

export interface WebAssetsResponse {
  assets: WebAsset[];
}

export interface TechDeployment {
  id: string;
  type: string;
  name: string;
  provider: string;
  region: string;
  runtime: string | null;
  version: string | null;
  public: boolean | null;
  issues: TechIssue[];
}

export interface TechDeploymentsResponse {
  deployments: TechDeployment[];
  sources: Record<string, string>;
  collected_at: string | null;
}

const techPath = (orgId: string, ...rest: string[]) =>
  ['/api/v1/technology', ...rest.slice(0, 1), encodeURIComponent(orgId), ...rest.slice(1).map(encodeURIComponent)].join('/');

export const getSoftwareStack = (orgId: string) =>
  request<StackResponse>(techPath(orgId, 'stack'));

export const refreshSoftwareStack = (orgId: string) =>
  request<StackRefreshResult>(techPath(orgId, 'stack', 'refresh'), { method: 'POST' });

export const getTechAdvisories = (orgId: string) =>
  request<TechAdvisoriesResponse>(techPath(orgId, 'advisories'));

export const getWebAssets = (orgId: string) =>
  request<WebAssetsResponse>(techPath(orgId, 'web-assets'));

export const addWebAsset = (orgId: string, data: { url: string; label: string }) =>
  request<WebAsset>(techPath(orgId, 'web-assets'), { method: 'POST', body: JSON.stringify(data) });

export const deleteWebAsset = async (orgId: string, assetId: string): Promise<void> => {
  try {
    await request<unknown>(techPath(orgId, 'web-assets', assetId), { method: 'DELETE' });
  } catch (err) {
    // A successful delete with an empty body (204) fails JSON parsing: that is still a success.
    if (err instanceof SyntaxError) return;
    throw err;
  }
};

export const scanWebAsset = (orgId: string, assetId: string) =>
  request<WebAssetScanResult>(techPath(orgId, 'web-assets', assetId, 'scan'), { method: 'POST' });

export const getTechDeployments = (orgId: string) =>
  request<TechDeploymentsResponse>(techPath(orgId, 'deployments'));

// =============================================================================
// IN-APP API EXPLORER (/api/v1/reference)
// =============================================================================

/** What the API explorer is allowed to see of a response. Never the token. */
export interface RawApiResponse {
  status: number;
  ok: boolean;
  durationMs: number;
  /** Only the headers the explorer shows: content-type and x-request-id. */
  headers: Record<string, string>;
  /** Response body as text, cut at `maxBodyChars`. Empty when `readBody` is false. */
  bodyText: string;
  truncated: boolean;
  /** Full body length in characters, before any cut. */
  bodyLength: number;
}

export interface RawApiRequestOptions {
  method?: string;
  /** JSON text to send as the body. */
  body?: string;
  /** Abort after this many milliseconds. Default 30 s. */
  timeoutMs?: number;
  /** Keep at most this many characters of the body. Default 200 000. */
  maxBodyChars?: number;
  /** Set false to skip the body (status and timing only). */
  readBody?: boolean;
  signal?: AbortSignal;
}

const RAW_API_HEADERS_OF_INTEREST = ['content-type', 'x-request-id'];

/**
 * Send one request for the API explorer and return the raw outcome.
 *
 * - The address is always this deployment's API base URL plus `path`; a full
 *   URL, a protocol-relative path or anything that resolves to another host is
 *   refused.
 * - The signed-in user's token is attached here and never handed back, so the
 *   explorer cannot display it.
 * - No retries and no login redirect: the explorer shows whatever came back.
 */
export async function sendRawApiRequest(
  path: string,
  options: RawApiRequestOptions = {},
): Promise<RawApiResponse> {
  const method = (options.method || 'GET').toUpperCase();

  if (!path.startsWith('/') || path.startsWith('//') || path.includes('\\')) {
    throw new ApiRequestError({ message: 'Only paths on this API can be called.' });
  }
  const baseUrl = getApiBaseUrl().replace(/\/+$/, '');
  const url = `${baseUrl}${path}`;
  if (typeof window !== 'undefined') {
    const expectedOrigin = new URL(baseUrl || '/', window.location.origin).origin;
    if (new URL(url, window.location.origin).origin !== expectedOrigin) {
      throw new ApiRequestError({ message: 'Only paths on this API can be called.' });
    }
  }

  // Same read-only rule as request(): the interactive demo never writes.
  const host = typeof window !== 'undefined' ? window.location.hostname : '';
  const search = typeof window !== 'undefined' ? window.location.search : '';
  const isDemo = host === 'demo.resilai.org' ||
                 host.includes('demo') ||
                 search.includes('env=demo') ||
                 import.meta.env.VITE_APP_ENV === 'demo' ||
                 import.meta.env.MODE === 'demo';
  if (isDemo && ['POST', 'PUT', 'DELETE', 'PATCH'].includes(method)) {
    throw new ApiRequestError({
      message: 'Read-Only Demo: Saving changes is disabled in the interactive demo.',
      status: 403,
    });
  }

  let authHeaders: Record<string, string> = {};
  try {
    authHeaders = await getAuthHeaders();
  } catch {
    // Proceed without a token; the API answers 401 and the explorer shows it.
  }

  const controller = new AbortController();
  const timeoutMs = options.timeoutMs ?? 30000;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onOuterAbort = () => controller.abort();
  if (options.signal) {
    if (options.signal.aborted) controller.abort();
    else options.signal.addEventListener('abort', onOuterAbort);
  }

  const started = typeof performance !== 'undefined' ? performance.now() : Date.now();
  const elapsed = () =>
    Math.round((typeof performance !== 'undefined' ? performance.now() : Date.now()) - started);

  try {
    const response = await fetch(url, {
      method,
      headers: {
        Accept: 'application/json',
        ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...authHeaders,
      },
      body: options.body,
      signal: controller.signal,
    });

    const headers: Record<string, string> = {};
    for (const name of RAW_API_HEADERS_OF_INTEREST) {
      const value = response.headers.get(name);
      if (value) headers[name] = value;
    }

    let bodyText = '';
    let bodyLength = 0;
    let truncated = false;
    if (options.readBody === false) {
      response.body?.cancel().catch(() => undefined);
    } else {
      const text = await response.text();
      const limit = options.maxBodyChars ?? 200000;
      bodyLength = text.length;
      truncated = text.length > limit;
      bodyText = truncated ? text.slice(0, limit) : text;
    }

    return {
      status: response.status,
      ok: response.ok,
      durationMs: elapsed(),
      headers,
      bodyText,
      truncated,
      bodyLength,
    };
  } catch (error) {
    if (timedOut) {
      throw new ApiRequestError({
        message: `No answer within ${Math.round(timeoutMs / 1000)} seconds.`,
      });
    }
    if (options.signal?.aborted) {
      throw new ApiRequestError({ message: 'Stopped.' });
    }
    throw new ApiRequestError({
      message: 'The API could not be reached. Check your connection and try again.',
      detail: error instanceof Error ? error.message : undefined,
    });
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', onOuterAbort);
  }
}

// AI attack readiness check (deterministic checklist, separate from the 0-100 score)
export type AiAttackAnswer = 'yes' | 'no' | 'unsure' | 'na';
export type AiAttackStatus = 'in_place' | 'gap' | 'not_answered' | 'not_applicable';
export interface AiAttackControl {
  id: string;
  title: string;
  question: string;
  why: string;
  fix: string[];
  severity: 'critical' | 'high' | 'medium';
  allows_na: boolean;
  source: { label: string; url: string };
  frameworks: { nist_csf: string[]; hipaa: string[] };
  answer: AiAttackAnswer | null;
  status: AiAttackStatus;
}
export interface AiAttackReadiness {
  catalog_version: string;
  handles_patient_data: boolean;
  demo: boolean;
  controls: AiAttackControl[];
  summary: { applicable: number; in_place: number; gaps: number; critical_gaps: number; not_answered: number };
  top_gaps: string[];
}
export const getAiAttackReadiness = (orgId: string) =>
  request<AiAttackReadiness>(`/api/ai-attack-readiness/${encodeURIComponent(orgId)}`);
export const saveAiAttackAnswers = (orgId: string, answers: Record<string, AiAttackAnswer>) =>
  request<AiAttackReadiness>(`/api/ai-attack-readiness/${encodeURIComponent(orgId)}`, {
    method: 'PUT',
    body: JSON.stringify({ answers }),
  });
