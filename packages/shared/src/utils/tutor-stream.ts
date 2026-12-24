/** The legacy tutor endpoint emits one JSON data line per SSE event. */
export class TutorStream {
  private pending = '';
  private chunks: string[] = [];
  done = false;

  push(chunk: string, onChunk: (text: string) => void): void {
    if (this.done) return;
    const lines = (this.pending + chunk).split('\n');
    this.pending = lines.pop() || '';
    for (const line of lines) {
      if (!line.startsWith('data:')) continue;
      const data = line.slice(5).trim();
      if (!data) continue;
      if (data === '[DONE]') {
        this.done = true;
        return;
      }
      let event;
      try {
        event = JSON.parse(data);
      } catch {
        throw new Error('模型响应格式异常');
      }
      if (event?.error) {
        throw new Error(typeof event.error === 'string' ? event.error : '模型响应失败');
      }
      const text = event?.choices?.[0]?.delta?.content ?? event?.content ?? event?.text;
      if (typeof text !== 'string' || !text) continue;
      this.chunks.push(text);
      onChunk(text);
    }
    if (this.pending.length > 1024 * 1024) throw new Error('模型响应过长');
  }

  finish(): string {
    if (!this.done) throw new Error('模型响应中断');
    return this.chunks.join('');
  }
}
