import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLiveEvents } from "./useLiveEvents";
import { setAccessToken } from "../auth/token";

class FakeSocket {
  static instances: FakeSocket[] = [];

  url: string;
  protocols: string | string[] | undefined;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(url: string, protocols?: string | string[]) {
    this.url = url;
    this.protocols = protocols;
    FakeSocket.instances.push(this);
  }

  close() {
    this.onclose?.();
  }
}

beforeEach(() => {
  FakeSocket.instances = [];
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeSocket);
  setAccessToken("token-1");
});

afterEach(() => {
  setAccessToken(null);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useLiveEvents", () => {
  it("forwards events, ignores heartbeats, and reconnects after a drop", () => {
    const handler = vi.fn();
    const { result, unmount } = renderHook(() => useLiveEvents(handler));

    expect(result.current).toBe("connecting");
    expect(FakeSocket.instances).toHaveLength(1);
    expect(FakeSocket.instances[0].url).toContain("/api/v1/ws/events");
    expect(FakeSocket.instances[0].protocols).toEqual(["bearer", "token-1"]);

    act(() => {
      FakeSocket.instances[0].onopen?.();
      FakeSocket.instances[0].onmessage?.({
        data: JSON.stringify({ type: "heartbeat" }),
      });
      FakeSocket.instances[0].onmessage?.({ data: "{not json" });
      FakeSocket.instances[0].onmessage?.({
        data: JSON.stringify({ type: "device_status", up: false }),
      });
    });
    expect(handler).toHaveBeenCalledTimes(1);
    expect(handler).toHaveBeenCalledWith({ type: "device_status", up: false });
    expect(result.current).toBe("live");

    act(() => FakeSocket.instances[0].onclose?.());
    expect(result.current).toBe("connecting");
    expect(FakeSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1_999));
    expect(FakeSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(FakeSocket.instances).toHaveLength(2);

    unmount();
    act(() => vi.advanceTimersByTime(30_000));
    expect(FakeSocket.instances).toHaveLength(2);
  });
});
