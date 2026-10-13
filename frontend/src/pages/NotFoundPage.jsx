import { Button, Card, EmptyState } from '../components/ui'
export default function NotFoundPage() {
  return <Card><EmptyState title="This page took a different route." action={<Button to="/catalogue">Back to catalogue</Button>}>We couldn’t find this page. Your agent is still here when you need it.</EmptyState></Card>
}
