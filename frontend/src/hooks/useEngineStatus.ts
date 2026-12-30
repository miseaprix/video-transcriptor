import { useQuery } from '@tanstack/react-query'

import { getEngineStatus } from '../lib/api'
import { useConfig } from '../lib/config'

export function useEngineStatus() {
  const { config } = useConfig()
  return useQuery({
    queryKey: ['engine'],
    queryFn: getEngineStatus,
    placeholderData: config.engine,
    staleTime: 10_000,
    refetchInterval: 30_000,
    retry: 1,
  })
}
