import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@radix-ui/themes'
import { ArrowsOutIcon } from '@phosphor-icons/react'
import { apiBlob, apiRequest } from '../api/client'
import { ErrorNotice, Loading } from './Feedback'

export function ReceiptImage({ id }: { id: string }) {
  const [failed, setFailed] = useState(false)
  const [previewUrl, setPreviewUrl] = useState('')
  const image = useQuery({
    queryKey: ['receipt-image', id],
    queryFn: ({ signal }) =>
      apiRequest<{ image_url: string; preview_url?: string | null }>(
        '/api/receipts/' + id + '/image-url',
        { signal },
      ),
    staleTime: 120_000,
    refetchInterval: 120_000,
  })
  const previewPath = image.data?.preview_url
  const preview = useQuery({
    queryKey: ['receipt-image-preview', id],
    queryFn: ({ signal }) => apiBlob(previewPath!, { signal }),
    enabled: Boolean(previewPath),
    staleTime: Infinity,
  })
  useEffect(() => {
    if (!preview.data) {
      setPreviewUrl('')
      return
    }
    const url = URL.createObjectURL(preview.data)
    setPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [preview.data])
  const displayedUrl = previewPath ? previewUrl : image.data?.image_url
  return (
    <section className="surface receipt-photo">
      <div className="section-header">
        <h2>Оригинал чека</h2>
        {image.data && (
          <a
            href={image.data.image_url}
            target="_blank"
            rel="noreferrer"
            aria-label="Открыть оригинал чека"
          >
            <ArrowsOutIcon size={20} />
          </a>
        )}
      </div>
      {image.isPending ? (
        <Loading label="Загружаем фото" />
      ) : image.isError ? (
        <ErrorNotice error={image.error} retry={() => void image.refetch()} />
      ) : previewPath && preview.isError ? (
        <ErrorNotice error={preview.error} retry={() => void preview.refetch()} />
      ) : failed ? (
        <div className="image-error">
          <p>Не удалось загрузить фото.</p>
          <Button
            variant="soft"
            onClick={() => {
              setFailed(false)
              if (previewPath) void preview.refetch()
              else void image.refetch()
            }}
          >
            Обновить фото
          </Button>
        </div>
      ) : displayedUrl ? (
        <a href={displayedUrl} target="_blank" rel="noreferrer" className="receipt-photo-link">
          <img
            src={displayedUrl}
            alt="Оригинальная фотография чека"
            onError={() => setFailed(true)}
          />
        </a>
      ) : (
        <Loading label="Загружаем фото" />
      )}
    </section>
  )
}
