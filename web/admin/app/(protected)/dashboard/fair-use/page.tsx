"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import { useState, useEffect, useCallback, useRef, useReducer } from "react";
import { useAuthFetch } from "@/hooks/useAuthToken";
import { useLatestRequest } from "@/hooks/useLatestRequest";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Search,
  RefreshCw,
  ChevronLeft,
  Shield,
  ShieldAlert,
  ShieldOff,
  ShieldCheck,
} from "lucide-react";

interface FlaggedUser {
  uid: string;
  stage: string;
  violation_count_7d?: number;
  violation_count_30d?: number;
  last_classifier_score?: number;
  last_classifier_type?: string;
  updated_at?: string;
  last_violation_at?: string;
  throttle_until?: string;
  restrict_until?: string;
}

interface FairUseEvent {
  id: string;
  case_ref?: string;
  new_stage?: string;
  previous_stage?: string;
  enforcement_action?: string;
  trigger?: string;
  classifier?: {
    misuse_score?: number;
    usage_type?: string;
  };
  resolved?: boolean;
  resolved_at?: string;
  resolved_by?: string;
  admin_notes?: string;
  created_at?: string;
}

interface UserDetail {
  uid: string;
  state: Record<string, unknown>;
  events: FairUseEvent[];
  profile: {
    email?: string;
    name?: string;
    subscription_plan?: string;
  };
}

function stageBadge(stage: string) {
  switch (stage) {
    case "warning":
      return (
        <Badge
          variant="outline"
          className="border-yellow-300 bg-yellow-50 text-yellow-800 dark:border-yellow-800 dark:bg-yellow-950/40 dark:text-yellow-200"
        >
          <ShieldAlert className="mr-1 h-3 w-3" />
          Warning
        </Badge>
      );
    case "throttle":
      return (
        <Badge
          variant="outline"
          className="border-orange-300 bg-orange-50 text-orange-800 dark:border-orange-800 dark:bg-orange-950/40 dark:text-orange-200"
        >
          <ShieldOff className="mr-1 h-3 w-3" />
          Throttle
        </Badge>
      );
    case "restrict":
      return (
        <Badge variant="destructive">
          <Shield className="mr-1 h-3 w-3" />
          Restrict
        </Badge>
      );
    case "none":
      return (
        <Badge
          variant="outline"
          className="border-green-300 bg-green-50 text-green-800 dark:border-green-800 dark:bg-green-950/40 dark:text-green-200"
        >
          <ShieldCheck className="mr-1 h-3 w-3" />
          None
        </Badge>
      );
    default:
      return <Badge variant="secondary">{stage}</Badge>;
  }
}

function formatDate(dateStr?: string) {
  if (!dateStr) return "-";
  try {
    return new Date(dateStr).toLocaleString();
  } catch {
    return dateStr;
  }
}

export default function FairUsePage() {
  const { fetchWithAuth, token } = useAuthFetch();
  const { access, can } = useAdminAccess();
  // subscription_plan is a financial field: the wall strips it from the
  // user-detail response without finance:read, so the missing value must
  // read as restricted, never fall back to "basic". Unknown access is
  // treated as restricted until it loads.
  const planRestricted = access ? !can("finance:read") : true;
  const [flaggedUsers, setFlaggedUsers] = useState<FlaggedUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [stageFilter, setStageFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedUser, setSelectedUser] = useState<UserDetail | null>(null);
  const [userLoading, setUserLoading] = useState(false);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [listError, setListError] = useState<string | null>(null);
  const [revision, refreshList] = useReducer((n) => n + 1, 0);
  const beginList = useLatestRequest();
  const beginSelection = useLatestRequest();
  const pendingWrites = useRef(new Map<string, Promise<Response>>());

  const fetchFlaggedUsers = useCallback(async () => {
    const current = beginList();
    if (!token) return;
    try {
      setLoading(true);
      setListError(null);
      const params = new URLSearchParams();
      if (stageFilter) params.set("stage", stageFilter);
      const res = await fetchWithAuth(`/api/omi/fair-use/flagged?${params}`);
      if (!res.ok) throw new Error(`Failed to fetch: ${res.status}`);
      const data = await res.json();
      if (current()) setFlaggedUsers(data.users || []);
    } catch (err) {
      if (!current()) return;
      setFlaggedUsers([]);
      setListError(
        err instanceof Error ? err.message : "Failed to fetch flagged users"
      );
    } finally {
      if (current()) setLoading(false);
    }
  }, [fetchWithAuth, stageFilter, token, beginList]);

  useEffect(() => {
    fetchFlaggedUsers();
  }, [fetchFlaggedUsers, revision]);

  const readDetail = async (uid: string): Promise<UserDetail> => {
    const res = await fetchWithAuth(
      `/api/omi/fair-use/user/${encodeURIComponent(uid)}`
    );
    if (!res.ok) throw new Error(`Failed to fetch: ${res.status}`);
    const user = await res.json();
    if (user.uid !== uid)
      throw new Error("User lookup returned a different account.");
    return user;
  };

  const clearSelection = () => {
    beginSelection();
    setSelectedUser(null);
    setActionLoading(null);
    setUserLoading(false);
    setError(null);
  };

  const fetchUserDetail = async (query: string, byCase = false) => {
    const current = beginSelection();
    setUserLoading(true);
    setError(null);
    try {
      let uid = query;
      if (byCase) {
        const res = await fetchWithAuth(
          `/api/omi/fair-use/case/${encodeURIComponent(query)}`
        );
        if (res.status === 404) throw new Error(`Case ${query} not found`);
        if (!res.ok) throw new Error(`Failed to fetch: ${res.status}`);
        uid = (await res.json()).uid;
        if (!current()) return;
        if (!uid) throw new Error("Case has no user.");
      }
      // Back can be followed by reopening the same account while its write
      // is still pending. Read that account only once the write settles.
      const pending = pendingWrites.current.get(uid);
      if (pending) {
        await pending.catch(() => undefined);
        if (!current()) return;
      }
      const user = await readDetail(uid);
      if (current()) setSelectedUser(user);
    } catch (err) {
      if (current())
        setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      if (current()) setUserLoading(false);
    }
  };

  const handleSearch = () => {
    const query = searchQuery.trim();
    if (query) void fetchUserDetail(query, query.startsWith("FU-"));
  };

  const runAction = async (
    uid: string,
    action: string,
    path: string,
    prompt: string,
    changesList = true
  ) => {
    if (actionLoading || pendingWrites.current.has(uid) || !confirm(prompt))
      return;
    const current = beginSelection();
    setActionLoading(action);
    setError(null);
    try {
      const post = fetchWithAuth(
        `/api/omi/fair-use/user/${encodeURIComponent(uid)}/${path}`,
        { method: "POST" }
      );
      pendingWrites.current.set(uid, post);
      const response = await post.finally(() =>
        pendingWrites.current.delete(uid)
      );
      if (!response.ok) throw new Error(`Failed: ${response.status}`);
      // Refresh the *current* stage filter even if the operator moved on.
      if (changesList) refreshList();
      if (!current()) return;
      try {
        const user = await readDetail(uid);
        if (current()) setSelectedUser(user);
      } catch {
        if (!current()) return;
        setSelectedUser(null);
        setError(
          "Change saved. Could not reload this user. Open the record again to verify it."
        );
      }
    } catch (err) {
      if (current())
        setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      if (current()) setActionLoading(null);
    }
  };

  const handleReset = (uid: string) =>
    runAction(
      uid,
      "reset",
      "reset",
      "Reset this user's fair use state to clean? This will clear all enforcement."
    );
  const handleSetStage = (uid: string, stage: string) =>
    runAction(
      uid,
      `stage-${stage}`,
      `set-stage?stage=${stage}`,
      `Set this user's stage to "${stage}"?`
    );
  const handleResolveEvent = (uid: string, eventId: string) =>
    runAction(
      uid,
      `resolve-${eventId}`,
      `resolve-event/${encodeURIComponent(eventId)}`,
      "Mark this event as resolved?",
      false
    );

  // User detail view
  if (selectedUser) {
    const state = selectedUser.state;
    return (
      <div className="space-y-6">
        <AdminPageHeader
          title="User Fair Use Detail"
          description="Review the current enforcement stage and event history before taking action."
          actions={
            <Button variant="ghost" size="sm" onClick={clearSelection}>
              <ChevronLeft className="mr-1 h-4 w-4" /> Back
            </Button>
          }
        />

        {error && (
          <div
            role="alert"
            className="rounded-md bg-destructive/10 px-4 py-2 text-sm text-destructive"
          >
            {error}
          </div>
        )}

        {/* Profile + State */}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Profile</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm [overflow-wrap:anywhere]">
              <div>
                <span className="text-muted-foreground">UID:</span>{" "}
                <code className="text-xs">{selectedUser.uid}</code>
              </div>
              <div>
                <span className="text-muted-foreground">Email:</span>{" "}
                {selectedUser.profile.email || "-"}
              </div>
              <div>
                <span className="text-muted-foreground">Name:</span>{" "}
                {selectedUser.profile.name || "-"}
              </div>
              <div>
                <span className="text-muted-foreground">Plan:</span>{" "}
                {planRestricted ? (
                  <Badge variant="outline">Restricted</Badge>
                ) : (
                  <Badge variant="outline">
                    {selectedUser.profile.subscription_plan || "basic"}
                  </Badge>
                )}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Enforcement State</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm [overflow-wrap:anywhere]">
              <div className="flex items-center gap-2">
                <span className="text-muted-foreground">Stage:</span>{" "}
                {stageBadge((state.stage as string) || "none")}
              </div>
              <div>
                <span className="text-muted-foreground">Violations (7d):</span>{" "}
                {(state.violation_count_7d as number) ?? 0}
              </div>
              <div>
                <span className="text-muted-foreground">Violations (30d):</span>{" "}
                {(state.violation_count_30d as number) ?? 0}
              </div>
              <div>
                <span className="text-muted-foreground">Classifier Score:</span>{" "}
                {(state.last_classifier_score as number)?.toFixed(2) ?? "-"}
              </div>
              <div>
                <span className="text-muted-foreground">Classifier Type:</span>{" "}
                {(state.last_classifier_type as string) || "-"}
              </div>
              <div>
                <span className="text-muted-foreground">Last Violation:</span>{" "}
                {formatDate(state.last_violation_at as string)}
              </div>
              <div>
                <span className="text-muted-foreground">Updated:</span>{" "}
                {formatDate(state.updated_at as string)}
              </div>
              {typeof state.reset_by === "string" && (
                <div>
                  <span className="text-muted-foreground">Last Reset By:</span>{" "}
                  <code className="text-xs">{state.reset_by}</code> at{" "}
                  {formatDate(state.reset_at as string)}
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Actions */}
        <Card>
          <CardHeader>
            <CardTitle className="text-lg">Admin Actions</CardTitle>
            <CardDescription>
              Changes take effect within 60 seconds (backend cache TTL).
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={actionLoading !== null}
              onClick={() => handleReset(selectedUser.uid)}
            >
              {actionLoading === "reset" ? "Resetting..." : "Reset to Clean"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="border-yellow-300 text-yellow-800 hover:bg-yellow-50 dark:border-yellow-800 dark:text-yellow-200 dark:hover:bg-yellow-950/40"
              disabled={
                actionLoading !== null || (state.stage as string) === "warning"
              }
              onClick={() => handleSetStage(selectedUser.uid, "warning")}
            >
              Set Warning
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="border-orange-300 text-orange-800 hover:bg-orange-50 dark:border-orange-800 dark:text-orange-200 dark:hover:bg-orange-950/40"
              disabled={
                actionLoading !== null || (state.stage as string) === "throttle"
              }
              onClick={() => handleSetStage(selectedUser.uid, "throttle")}
            >
              Set Throttle
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={
                actionLoading !== null || (state.stage as string) === "restrict"
              }
              onClick={() => handleSetStage(selectedUser.uid, "restrict")}
            >
              Set Restrict
            </Button>
          </CardContent>
        </Card>

        {/* Events */}
        <Card>
          <CardHeader>
            <CardTitle className="text-lg">Violation Events</CardTitle>
            <CardDescription>
              {selectedUser.events.length} event(s)
            </CardDescription>
          </CardHeader>
          <CardContent>
            {selectedUser.events.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No events recorded.
              </p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Case Ref</TableHead>
                    <TableHead>Stage Change</TableHead>
                    <TableHead>Score</TableHead>
                    <TableHead>Trigger</TableHead>
                    <TableHead>Created</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Action</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {selectedUser.events.map((event) => (
                    <TableRow key={event.id}>
                      <TableCell className="font-mono text-xs">
                        {event.case_ref || "-"}
                      </TableCell>
                      <TableCell>
                        {event.previous_stage && event.new_stage ? (
                          <span>
                            {stageBadge(event.previous_stage)}{" "}
                            <span className="mx-1">→</span>{" "}
                            {stageBadge(event.new_stage)}
                          </span>
                        ) : (
                          stageBadge(event.new_stage || "none")
                        )}
                      </TableCell>
                      <TableCell>
                        {event.classifier?.misuse_score?.toFixed(2) ?? "-"}
                      </TableCell>
                      <TableCell>
                        {event.trigger || event.classifier?.usage_type || "-"}
                      </TableCell>
                      <TableCell className="text-xs">
                        {formatDate(event.created_at)}
                      </TableCell>
                      <TableCell>
                        {event.resolved ? (
                          <Badge
                            variant="outline"
                            className="border-green-300 bg-green-50 text-green-800 dark:border-green-800 dark:bg-green-950/40 dark:text-green-200"
                          >
                            Resolved
                          </Badge>
                        ) : (
                          <Badge
                            variant="outline"
                            className="border-red-300 bg-red-50 text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200"
                          >
                            Active
                          </Badge>
                        )}
                      </TableCell>
                      <TableCell>
                        {!event.resolved && (
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={actionLoading !== null}
                            onClick={() =>
                              handleResolveEvent(selectedUser.uid, event.id)
                            }
                          >
                            {actionLoading === `resolve-${event.id}`
                              ? "Resolving..."
                              : "Resolve"}
                          </Button>
                        )}
                        {event.resolved && event.admin_notes && (
                          <span className="text-xs text-muted-foreground">
                            {event.admin_notes}
                          </span>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      </div>
    );
  }

  // Main list view
  return (
    <div className="space-y-6">
      <AdminPageHeader
        title="Fair Use Admin"
        description="Find a case or review users with active enforcement."
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={fetchFlaggedUsers}
            disabled={loading}
          >
            <RefreshCw
              className={`mr-1 h-4 w-4 ${loading ? "animate-spin" : ""}`}
            />{" "}
            Refresh
          </Button>
        }
      />

      {error && (
        <div
          role="alert"
          className="rounded-md bg-destructive/10 px-4 py-2 text-sm text-destructive"
        >
          {error}
        </div>
      )}

      {/* Search */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Lookup</CardTitle>
          <CardDescription>
            Search by case reference (FU-XXXX) or user UID
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              aria-label="Case reference or user UID"
              placeholder="FU-A92A2893DF4A or user UID..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
            />
            <Button
              onClick={handleSearch}
              disabled={userLoading || !searchQuery.trim()}
            >
              <Search className="mr-1 h-4 w-4" />{" "}
              {userLoading ? "Searching..." : "Search"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Stage filter */}
      <div
        role="group"
        aria-label="Enforcement stage"
        className="flex flex-wrap gap-2"
      >
        {["", "warning", "throttle", "restrict"].map((stage) => (
          <Button
            key={stage}
            aria-pressed={stageFilter === stage}
            variant={stageFilter === stage ? "default" : "outline"}
            size="sm"
            onClick={() => {
              clearSelection();
              setStageFilter(stage);
            }}
          >
            {stage === ""
              ? "All Stages"
              : stage.charAt(0).toUpperCase() + stage.slice(1)}
          </Button>
        ))}
      </div>

      {/* Flagged users table */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Flagged Users</CardTitle>
          <CardDescription>
            {loading
              ? "Loading..."
              : listError
              ? "Flagged users unavailable"
              : `${flaggedUsers.length} user(s) with active enforcement`}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div
              role="status"
              aria-label="Loading flagged users"
              className="flex justify-center py-8"
            >
              <RefreshCw className="h-6 w-6 animate-spin text-muted-foreground" />
            </div>
          ) : listError ? (
            <p role="alert" className="text-sm text-destructive">
              {listError}. Try Refresh.
            </p>
          ) : flaggedUsers.length === 0 ? (
            <p className="py-8 text-center text-sm text-muted-foreground">
              No flagged users found.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>UID</TableHead>
                  <TableHead>Stage</TableHead>
                  <TableHead>Violations (7d)</TableHead>
                  <TableHead>Violations (30d)</TableHead>
                  <TableHead>Classifier</TableHead>
                  <TableHead>Last Updated</TableHead>
                  <TableHead>Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {flaggedUsers.map((u) => (
                  <TableRow
                    key={u.uid}
                    className="cursor-pointer hover:bg-accent/50"
                    onClick={() => fetchUserDetail(u.uid)}
                  >
                    <TableCell className="font-mono text-xs">
                      {u.uid.slice(0, 12)}...
                    </TableCell>
                    <TableCell>{stageBadge(u.stage)}</TableCell>
                    <TableCell>{u.violation_count_7d ?? 0}</TableCell>
                    <TableCell>{u.violation_count_30d ?? 0}</TableCell>
                    <TableCell>
                      {u.last_classifier_score !== undefined
                        ? `${u.last_classifier_score.toFixed(2)} (${
                            u.last_classifier_type || "-"
                          })`
                        : "-"}
                    </TableCell>
                    <TableCell className="text-xs">
                      {formatDate(u.updated_at)}
                    </TableCell>
                    <TableCell>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          fetchUserDetail(u.uid);
                        }}
                      >
                        View
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
