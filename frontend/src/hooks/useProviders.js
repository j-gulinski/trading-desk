import { apiGet } from '../services/apiClient.js'
import { endpoints } from '../services/endpoints.js'
import { PROVIDERS_POLL_INTERVAL_MS } from '../config/marketData.js'
import { usePolling } from './usePolling.js'

export function useProviders() {
  return usePolling(
    ({ signal }) => apiGet(endpoints.marketData.providers, { signal }),
    { intervalMs: PROVIDERS_POLL_INTERVAL_MS },
  )
}
