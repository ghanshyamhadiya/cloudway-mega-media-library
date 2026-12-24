import type { QueryClient } from "@tanstack/react-query";

/** Account changes and sync affect every view of the same indexed content. */
export async function invalidateCloudContent(client: QueryClient) {
  await Promise.all(
    ["cloud-accounts", "indexed-files", "library-files", "playback", "playback-neighbors", "file-cache"].map(
      (key) => client.invalidateQueries({ queryKey: [key] }),
    ),
  );
}
