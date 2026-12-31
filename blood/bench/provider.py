"""A model provider that answers at once, so that a load test measures the gateway around it."""
import asyncio, json, sys

ANSWER = json.dumps({
    "id": "gen-bench-0001", "model": "acme/m-1", "status": "completed", "created_at": 1789000000,
    "output": [{"type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "ok"}]}],
    "usage": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18, "cost": 0.00000123},
    "openrouter_metadata": {"requested": "acme/m-1", "strategy": "direct", "attempt": 1, "endpoints": {"available": [{"provider": "Acme", "model": "acme/m-1", "selected": True}]}},
}).encode()
REPLY = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(ANSWER) + ANSWER


async def serve(reader, writer):
    try:
        while True:
            head = (await reader.readuntil(b"\r\n\r\n")).lower()
            size = int(head.split(b"content-length:")[1].split(b"\r\n")[0])
            await reader.readexactly(size)
            writer.write(REPLY)
    except (asyncio.IncompleteReadError, ConnectionError):
        writer.close()


async def main():
    server = await asyncio.start_server(serve, "127.0.0.1", int(sys.argv[1]))
    await server.serve_forever()

asyncio.run(main())
