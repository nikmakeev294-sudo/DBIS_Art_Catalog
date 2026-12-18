import { useEffect, useState } from 'react'
import { ExternalLink } from 'lucide-react'
import { detail, nextRelated } from '../api/client'
import { safeUrl } from '../api/catalog'
import { Dialog, Notice, Picture, label } from './Common'

export default function Details({ id, open, close, back }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setError('')
    detail(id, controller.signal)
      .then((d) => {
        if (!controller.signal.aborted) setData(d)
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message)
      })
    return () => controller.abort()
  }, [id, attempt])
  const [loadingKey, setLoadingKey] = useState('')
  const [moreError, setMoreError] = useState('')
  useEffect(() => {
    if (!loadingKey) return
    const ctrl = new AbortController()
    const key = loadingKey
    const request = data.next[key]
    setMoreError('')
    nextRelated(request, ctrl.signal)
      .then((page) => {
        if (ctrl.signal.aborted) return
        const known = new Set([id, ...data[key].map((a) => a.id)])
        const extra = page.items.filter((a) => !known.has(a.id))
        const next = page.page < page.total_pages ? { ...request, page: page.page + 1 } : null
        setData({ ...data, [key]: [...data[key], ...extra], next: { ...data.next, [key]: next } })
        if (page.partial) setMoreError('Отримано лише частину творів.')
        setLoadingKey('')
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setMoreError(e.message)
          setLoadingKey('')
        }
      })
    return () => ctrl.abort()
  }, [loadingKey, id, data])
  const a = data?.art
  const tour = safeUrl(data?.museum?.tour_url || data?.museum?.virtual_tour_url)
  return (
    <Dialog title="Про твір" onClose={close} wide>
      {back && (
        <button className="link" onClick={back}>
          ← До попереднього твору
        </button>
      )}
      {error ? (
        <Notice retry={() => setAttempt((n) => n + 1)}>{error}</Notice>
      ) : !a ? (
        <p>Завантаження…</p>
      ) : (
        <>
          <div className="detail">
            <div className="full-art">
              <Picture art={a} />
            </div>
            <div>
              <h2>{a.title}</h2>
              <p className="by">
                {label(a.artist_name)} · {label(a.year)}
              </p>
              <p>{label(a.description)}</p>
              {a.history && <p>{label(a.history)}</p>}
              {a.symbolism && <p>{label(a.symbolism)}</p>}
              <dl>
                {[
                  ['Стиль', a.style],
                  ['Матеріал', a.material],
                  ['Країна', a.country],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>{label(v)}</dd>
                  </div>
                ))}
              </dl>
              <h3>Художник</h3>
              <p>
                {label(a.artist_name)}{' '}
                {data.artist?.birth_year &&
                  ' · ' + label(data.artist.birth_year) + ' – ' + label(data.artist.death_year)}
              </p>
              {data.artist?.biography && <p>{label(data.artist.biography)}</p>}
              <h3>Музей</h3>
              <p>
                {label(a.museum_name)}
                {data.museum?.city && ', ' + label(data.museum.city)}
              </p>
              {tour?.startsWith('https://') && (
                <a className="link" href={tour} target="_blank" rel="noreferrer">
                  Віртуальний тур <ExternalLink size={15} />
                </a>
              )}
            </div>
          </div>
          {moreError && <Notice>{moreError}</Notice>}
          {data.errors.length > 0 && <Notice>{data.errors.join(' ')}</Notice>}
          {[
            ['byArtist', 'Інші роботи художника'],
            ['byMuseum', 'У цьому музеї'],
            ['similar', 'Рекомендовані твори'],
          ].map(
            ([key, name]) =>
              data[key] && (
                <section className="related" key={key}>
                  <h3>{name}</h3>
                  {data[key].length === 0 ? (
                    <small>Інших творів у вибірці немає.</small>
                  ) : (
                    <div>
                      {data[key].map((item) => (
                        <button key={item.id} onClick={() => open(item.id)}>
                          <Picture art={item} />
                          {item.title}
                        </button>
                      ))}
                    </div>
                  )}
                  {data.next?.[key] && (
                    <button
                      className="link"
                      disabled={Boolean(loadingKey)}
                      onClick={() => setLoadingKey(key)}
                    >
                      Показати ще
                    </button>
                  )}
                </section>
              ),
          )}
        </>
      )}
    </Dialog>
  )
}
