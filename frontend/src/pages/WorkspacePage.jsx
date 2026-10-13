import { Card, EmptyState, PageIntro } from '../components/ui'

export default function WorkspacePage({ eyebrow, title, description, emptyTitle, emptyText }) {
  return <><PageIntro eyebrow={eyebrow} title={title}>{description}</PageIntro>
    <Card><EmptyState title={emptyTitle}>{emptyText}</EmptyState></Card>
  </>
}
