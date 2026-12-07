export async function apiFetch<T> (
    path: string,
    options?: RequestInit
): Promise<T> {
    const res = await fetch(`/api${path}`, options);

    if (!res.ok) {
        let detail = res.statusText;

        try {
            const body = await res.json();

            if (body?.detail) {
                detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
            }
        } catch {

        }

        throw new Error(`${res.status}: ${detail}`);
    }

    if (res.status === 204) return undefined as T;

    return res.json() as Promise<T>;
}