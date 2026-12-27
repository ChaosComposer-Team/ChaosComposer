// A bounded midpoint estimate anchored to a monotonic clock, not Date.now().
// Select the lowest RTT in a small recent window to reduce variable delay bias.
export class PlaybackClock {
  private samples: { rtt: number; serverAtReceipt: number; receivedAt: number }[] = []

  observe(serverTime: string | undefined, sentAt: number, receivedAt: number, serverReceivedAt?: string): boolean {
    const server = Date.parse(serverTime ?? '')
    const rtt = receivedAt - sentAt
    if (!Number.isFinite(server) || !Number.isFinite(rtt) || rtt < 0 || rtt > 10_000) return false
    const processing = server - Date.parse(serverReceivedAt ?? '')
    const networkRtt = Number.isFinite(processing) ? Math.max(0, rtt - Math.max(0, processing)) : rtt
    this.samples = [...this.samples.filter(sample => receivedAt - sample.receivedAt < 60_000),
      { rtt: networkRtt, serverAtReceipt: server + networkRtt / 2, receivedAt }].slice(-8)
    return true
  }

  now(monotonic = performance.now()): number {
    const best = this.samples.reduce<(typeof this.samples)[number] | undefined>(
      (best, sample) => !best || sample.rtt < best.rtt ? sample : best, undefined,
    )
    return best ? best.serverAtReceipt + monotonic - best.receivedAt : Date.now()
  }

  get synchronised(): boolean { return this.samples.length > 0 }
}
