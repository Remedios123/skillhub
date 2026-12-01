import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { skillLifecycleApi } from '@/api/client'
import { Button } from '@/shared/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/shared/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/shared/ui/select'
import { toast } from '@/shared/lib/toast'

const scopes = ['NAMESPACE_ONLY', 'PRIVATE'] as const
type Visibility = typeof scopes[number]

export function SkillVisibilityDialog({ namespace, slug, visibility, disabled = false, open: controlledOpen, onOpenChange, onCloseAutoFocus, hideTrigger = false }: {
  namespace: string; slug: string; visibility: string; disabled?: boolean; open?: boolean; onOpenChange?: (open: boolean) => void; onCloseAutoFocus?: (event: Event) => void; hideTrigger?: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [internalOpen, setInternalOpen] = useState(false)
  const open = controlledOpen ?? internalOpen
  const setOpen = onOpenChange ?? setInternalOpen
  const [selectedTarget, setSelectedTarget] = useState<Visibility>()
  const [error, setError] = useState('')
  const state = useQuery({
    queryKey: ['skills', namespace, slug, 'visibility'],
    queryFn: () => skillLifecycleApi.getVisibility(namespace, slug),
    enabled: open,
  })
  const currentVisibility = state.data?.visibility ?? visibility
  const target = selectedTarget ?? scopes.find(scope => scope === currentVisibility)
  const pendingVisibility = state.data?.requestedVisibility
  const mutation = useMutation({
    mutationFn: (target: Visibility) => skillLifecycleApi.changeVisibility(namespace, slug, target),
    onSuccess: async (result) => {
      toast.success(t(result.reviewTaskId ? 'skillVisibility.submitted' : 'skillVisibility.saved'))
      setSelectedTarget(undefined)
      setOpen(false)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['skills'] }),
        queryClient.invalidateQueries({ queryKey: ['skill'] }),
        queryClient.invalidateQueries({ queryKey: ['my-skills'] }),
        queryClient.invalidateQueries({ queryKey: ['reviews'] }),
      ])
    },
    onError: (cause) => setError(cause instanceof Error ? cause.message : t('skillVisibility.failed')),
  })
  const expanding = target === 'NAMESPACE_ONLY' && currentVisibility === 'PRIVATE'
  const canChange = target !== undefined && target !== currentVisibility
  const handleOpenChange = (value: boolean) => {
    if (mutation.isPending) return
    setSelectedTarget(undefined)
    setError('')
    setOpen(value)
  }
  return <>
    {!hideTrigger && <Button data-analytics-id="skill.visibility.open" size="sm" variant="outline" disabled={disabled} onClick={(event) => {
      event.stopPropagation()
      handleOpenChange(true)
    }}>{t('skillVisibility.title')}</Button>}
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent onCloseAutoFocus={onCloseAutoFocus} closeAnalyticsId="skill.visibility.cancel" onClick={(event) => event.stopPropagation()}>
        <DialogHeader>
          <DialogTitle>{t('skillVisibility.title')}</DialogTitle>
          <DialogDescription>{t('skillVisibility.description')}</DialogDescription>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">{t('skillVisibility.current', { visibility: t(`skillVisibility.${currentVisibility}`) })}</p>
        {pendingVisibility && <p role="status" className="text-sm">{t('skillVisibility.pending', { visibility: t(`skillVisibility.${pendingVisibility}`) })}</p>}
        {state.isError && <p role="alert" className="text-sm text-destructive">{t('skillVisibility.failed')}</p>}
        <Select value={target ?? ''} onValueChange={(value) => {
          const scope = scopes.find(item => item === value)
          if (scope) setSelectedTarget(scope)
        }} disabled={mutation.isPending || Boolean(pendingVisibility)}>
          <SelectTrigger data-analytics-id="skill.visibility.interact" aria-label={t('skillVisibility.title')}><SelectValue placeholder={t('skillVisibility.selectTarget')}>{target === 'PRIVATE' ? t('publish.visibilityOptions.private') : undefined}</SelectValue></SelectTrigger>
          <SelectContent>
            <SelectItem data-analytics-id="skill.visibility.namespace" value="NAMESPACE_ONLY">{t('skillVisibility.NAMESPACE_ONLY')}</SelectItem>
            <SelectItem data-analytics-id="skill.visibility.private" value="PRIVATE">{t('skillVisibility.PRIVATE')}</SelectItem>
          </SelectContent>
        </Select>
        {canChange && <p className="text-sm text-muted-foreground">{t(expanding ? 'skillVisibility.expanding' : 'skillVisibility.narrowing')}</p>}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button data-analytics-id="skill.visibility.cancel" variant="outline" disabled={mutation.isPending} onClick={() => handleOpenChange(false)}>{t('dialog.cancel')}</Button>
          <Button data-analytics-id="skill.visibility.save" disabled={mutation.isPending || state.isLoading || state.isError || Boolean(pendingVisibility) || !canChange} onClick={() => { if (target) mutation.mutate(target) }}>{t(expanding ? 'skillVisibility.submit' : 'profile.save')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </>
}
