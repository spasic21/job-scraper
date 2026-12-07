export function timeAgo(iso: string | null | undefined): string | null {
    if (!iso) return null;

    const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);

    if (days <= 0) return "Today";
    if (days === 1) return "Yesterday";
    if (days < 30) return `${days} days ago`;
    
    const months = Math.floor(days / 30);

    return months === 1 ? "1 month ago" : `${months} months ago`;
}