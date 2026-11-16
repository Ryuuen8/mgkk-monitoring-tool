import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ProfilesAdmin from "./ProfilesAdmin";
import { api } from "../api/client";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: { ...actual.api, GET: vi.fn(), PUT: vi.fn(), DELETE: vi.fn() },
  };
});

const getMock = api.GET as unknown as Mock;
const putMock = api.PUT as unknown as Mock;
const deleteMock = api.DELETE as unknown as Mock;

const files = [
  {
    name: "generic-snmp.yaml",
    size_bytes: 1200,
    updated_at: "2026-11-16T10:00:00Z",
  },
  {
    name: "cisco-ios.yaml",
    size_bytes: 800,
    updated_at: "2026-11-16T09:00:00Z",
  },
];

const content = "schema_version: 1\nname: generic-snmp\n";

beforeEach(() => {
  getMock.mockImplementation((path: string) => {
    if (path === "/api/v1/profiles/files") return Promise.resolve({ data: files });
    return Promise.resolve({ data: { ...files[0], content } });
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ProfilesAdmin", () => {
  it("opens a file and saves validated content", async () => {
    putMock.mockResolvedValue({ data: files[0] });
    render(<ProfilesAdmin />);

    fireEvent.click(await screen.findByRole("button", { name: "generic-snmp.yaml" }));
    const editor = await screen.findByLabelText("Profile YAML");
    expect((editor as HTMLTextAreaElement).value).toContain("name: generic-snmp");

    fireEvent.change(editor, { target: { value: `${content}thresholds:\n` } });
    fireEvent.click(screen.getByRole("button", { name: "Save and validate" }));

    await waitFor(() =>
      expect(putMock).toHaveBeenCalledWith(
        "/api/v1/profiles/files/{filename}",
        expect.objectContaining({
          params: { path: { filename: "generic-snmp.yaml" } },
          body: { content: `${content}thresholds:\n` },
        }),
      ),
    );
    expect(await screen.findByText(/saved and validated/)).toBeTruthy();
  });

  it("shows validation errors and keeps the editor open", async () => {
    putMock.mockResolvedValue({
      error: { detail: "lab.yaml: match: rule required" },
    });
    render(<ProfilesAdmin />);

    fireEvent.click(await screen.findByRole("button", { name: "generic-snmp.yaml" }));
    const editor = await screen.findByLabelText("Profile YAML");
    fireEvent.change(editor, { target: { value: "broken" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and validate" }));

    expect(
      await screen.findByText("generic-snmp.yaml: lab.yaml: match: rule required"),
    ).toBeTruthy();
    expect((editor as HTMLTextAreaElement).value).toBe("broken");
  });

  it("deletes a file after confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    deleteMock.mockResolvedValue({});
    getMock.mockImplementation((path: string) => {
      if (path === "/api/v1/profiles/files") {
        return Promise.resolve({ data: deleteMock.mock.calls.length ? [files[1]] : files });
      }
      return Promise.resolve({ data: { ...files[0], content } });
    });
    render(<ProfilesAdmin />);

    fireEvent.click(await screen.findByRole("button", { name: "generic-snmp.yaml" }));
    await screen.findByLabelText("Profile YAML");
    fireEvent.click(screen.getByRole("button", { name: "Delete file" }));

    await waitFor(() =>
      expect(deleteMock).toHaveBeenCalledWith(
        "/api/v1/profiles/files/{filename}",
        { params: { path: { filename: "generic-snmp.yaml" } } },
      ),
    );
    expect(await screen.findByText("generic-snmp.yaml deleted.")).toBeTruthy();
  });
});
