export interface Env {
  REMINDER_KV?: KVNamespace;
  CANVAS_BASE_URL: string;
  CANVAS_API_TOKEN: string;
  TELEGRAM_BOT_TOKEN: string;
  TELEGRAM_CHAT_ID: string;
}

interface WeeklyLecture {
  weekday: number; // 0=Sun .. 6=Sat (JS Date.getUTCDay() in Cairo)
  startTime: string; // HH:MM
  title: string;
  location: string;
}

// Mohamed's Fall 2026-2027 Galala University Schedule (Africa/Cairo)
const WEEKLY_SCHEDULE: WeeklyLecture[] = [
  { weekday: 1, startTime: "09:00", title: "LAN 91 Lecture", location: "K CR305 ClassRoom" },
  { weekday: 1, startTime: "10:40", title: "AIE 241 Laboratory", location: "To be Announced" },
  { weekday: 1, startTime: "14:50", title: "CSE 261 Lecture", location: "J101 Auditorium" },
  { weekday: 3, startTime: "09:00", title: "CSE 261 Laboratory", location: "To be Announced" },
  { weekday: 3, startTime: "10:40", title: "MAT 231 Tutorial", location: "Q265 ClassRoom" },
  { weekday: 3, startTime: "13:10", title: "MAT 231 Lecture", location: "Q270 Lecture Room" },
  { weekday: 4, startTime: "10:40", title: "AIE 241 Lecture", location: "To be Announced" },
  { weekday: 4, startTime: "13:10", title: "AIE 323 Laboratory", location: "To be Announced" },
  { weekday: 4, startTime: "14:50", title: "AIE 323 Lecture", location: "To be Announced" },
];

const memoryDedup = new Set<string>();

async function wasSent(env: Env, key: string): Promise<boolean> {
  if (memoryDedup.has(key)) return true;
  if (!env.REMINDER_KV) return false;
  const val = await env.REMINDER_KV.get(key);
  return val !== null;
}

async function markSent(env: Env, key: string): Promise<void> {
  memoryDedup.add(key);
  if (env.REMINDER_KV) {
    await env.REMINDER_KV.put(key, "1", { expirationTtl: 60 * 60 * 24 * 14 });
  }
}

function isProject(text: string): boolean {
  const low = text.toLowerCase();
  return (
    low.includes("project") ||
    low.includes("capstone") ||
    low.includes("بروجكت") ||
    low.includes("مشروع")
  );
}

function classifyTypeAr(title: string, isQuiz?: boolean): string {
  if (isProject(title)) return "بروجكت";
  const low = title.toLowerCase();
  if (isQuiz || low.includes("quiz") || low.includes("exam") || low.includes("midterm")) return "كويز";
  return "أسايمنت";
}

function formatCairo(date: Date): string {
  return date.toLocaleString("en-GB", {
    timeZone: "Africa/Cairo",
    weekday: "short",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  });
}

async function sendTelegram(env: Env, title: string, body: string): Promise<void> {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_ID) return;
  const text = `🚨 *${title}*\n\n${body}`;
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: env.TELEGRAM_CHAT_ID,
      text,
      parse_mode: "Markdown",
    }),
  });
}

function getCairoNowParts(now: Date): { weekday: number; minutesOfDay: number; dateKey: string } {
  const fmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Africa/Cairo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    weekday: "short",
  });
  const parts = Object.fromEntries(fmt.formatToParts(now).map((p) => [p.type, p.value]));
  const dayMap: Record<string, number> = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  const hour = parseInt(parts.hour, 10) % 24;
  const minute = parseInt(parts.minute, 10);
  return {
    weekday: dayMap[parts.weekday] ?? 0,
    minutesOfDay: hour * 60 + minute,
    dateKey: `${parts.year}-${parts.month}-${parts.day}`,
  };
}

async function checkWeeklyLectures(env: Env, now: Date): Promise<number> {
  let sent = 0;
  const { weekday, minutesOfDay, dateKey } = getCairoNowParts(now);

  for (const lec of WEEKLY_SCHEDULE) {
    if (lec.weekday !== weekday) continue;
    const [h, m] = lec.startTime.split(":").map((x) => parseInt(x, 10));
    const lecMins = h * 60 + m;
    const diff = lecMins - minutesOfDay;

    // 10 minutes before lecture
    if (diff > 0 && diff <= 10) {
      const key = `lec:${dateKey}:${lec.startTime}:${lec.title}:10m`;
      if (!(await wasSent(env, key))) {
        await sendTelegram(
          env,
          `عندك محاضرة يا محمد بعد ${diff} دقيقة: ${lec.title}`,
          `المكان: ${lec.location}\nالساعة: ${lec.startTime}`
        );
        await markSent(env, key);
        sent++;
      }
    }

    // 5 to 20 minutes late
    if (diff <= -5 && diff >= -20) {
      const key = `lec:${dateKey}:${lec.startTime}:${lec.title}:late`;
      if (!(await wasSent(env, key))) {
        await sendTelegram(
          env,
          `متأخر على المحاضرة يا محمد (${Math.abs(diff)} دقيقة): ${lec.title}`,
          `المكان: ${lec.location}\nبدأت الساعة: ${lec.startTime}`
        );
        await markSent(env, key);
        sent++;
      }
    }
  }
  return sent;
}

async function checkCanvas(env: Env, now: Date): Promise<number> {
  if (!env.CANVAS_BASE_URL || !env.CANVAS_API_TOKEN) return 0;
  let sent = 0;
  const base = env.CANVAS_BASE_URL.replace(/\/$/, "");
  const headers = { Authorization: `Bearer ${env.CANVAS_API_TOKEN}` };

  // 1. Active courses -> unsubmitted assignments, quizzes, and projects
  const coursesRes = await fetch(`${base}/api/v1/courses?enrollment_state=active&per_page=30`, { headers });
  if (coursesRes.ok) {
    const courses = (await coursesRes.json()) as Array<{ id: number; name: string }>;
    for (const c of courses) {
      const aRes = await fetch(
        `${base}/api/v1/courses/${c.id}/assignments?include[]=submission&per_page=50`,
        { headers }
      );
      if (!aRes.ok) continue;
      const assignments = (await aRes.json()) as Array<{
        id: number;
        name: string;
        due_at: string | null;
        html_url: string;
        is_quiz_assignment?: boolean;
        submission?: { workflow_state?: string };
      }>;

      for (const a of assignments) {
        if (!a.name || a.name.includes("[Title Here]")) continue;
        const state = a.submission?.workflow_state ?? "unsubmitted";
        if (state !== "unsubmitted") continue;

        const proj = isProject(a.name);
        const typeAr = classifyTypeAr(a.name, a.is_quiz_assignment);
        const dueDate = a.due_at ? new Date(a.due_at) : null;
        const dueText = dueDate ? formatCairo(dueDate) : "بدون تاريخ تسليم محدد";

        // Alert once for any unsubmitted item
        const unsubKey = `unsub:${a.id}`;
        if (!(await wasSent(env, unsubKey))) {
          const title = proj
            ? `🚀🔥 بروجكت مهم متسلمش يا محمد: ${a.name}`
            : `عندك ${typeAr} متسلمش يا محمد: ${a.name}`;
          await sendTelegram(env, title, `المادة: ${c.name}\nالموعد: ${dueText}\n${a.html_url || ""}`);
          await markSent(env, unsubKey);
          sent++;
        }

        // Countdown reminders (24h, 2h, 10m)
        if (dueDate) {
          const minsLeft = (dueDate.getTime() - now.getTime()) / 60000;
          for (const thr of [1440, 120, 10]) {
            if (minsLeft > 0 && minsLeft <= thr && minsLeft >= Math.max(0, thr - 5)) {
              const remKey = `rem:${a.id}:${thr}`;
              if (!(await wasSent(env, remKey))) {
                const timeStr = thr >= 60 ? `${thr / 60} ساعة` : `${thr} دقيقة`;
                const title = proj
                  ? `🚀🔥 بروجكت مهم يا محمد بعد ${timeStr}: ${a.name}`
                  : `عندك ${typeAr} يا محمد بعد ${timeStr}: ${a.name}`;
                await sendTelegram(env, title, `المادة: ${c.name}\nالموعد: ${dueText}\n${a.html_url || ""}`);
                await markSent(env, remKey);
                sent++;
              }
            }
          }
        }
      }
    }
  }

  // 2. Canvas unread inbox messages & announcements
  const streamRes = await fetch(
    `${base}/api/v1/users/self/activity_stream?only_active_courses=true&per_page=15`,
    { headers }
  );
  if (streamRes.ok) {
    const items = (await streamRes.json()) as Array<{
      id: number;
      type: string;
      title?: string;
      message?: string;
      html_url?: string;
    }>;
    for (const item of items) {
      if (!["Announcement", "Message", "Conversation"].includes(item.type)) continue;
      const key = `stream:${item.id}`;
      if (await wasSent(env, key)) continue;
      const itemTitle = item.title || "رسالة جديدة على كانفاس";
      const proj = isProject(`${itemTitle} ${item.message || ""}`);
      const title = proj
        ? `🚀🔥 رسالة بروجكت جديدة على كانفاس يا محمد: ${itemTitle}`
        : `رسالة جديدة على كانفاس يا محمد: ${itemTitle}`;
      await sendTelegram(env, title, `${(item.message || "").slice(0, 300)}\n${item.html_url || base}`);
      await markSent(env, key);
      sent++;
    }
  }

  return sent;
}

async function runAll(env: Env): Promise<{ lectures: number; canvas: number }> {
  const now = new Date();
  const lectures = await checkWeeklyLectures(env, now);
  const canvas = await checkCanvas(env, now);
  return { lectures, canvas };
}

export default {
  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(runAll(env));
  },

  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/run") {
      const result = await runAll(env);
      return Response.json({ status: "ok", ...result });
    }
    return Response.json({
      service: "Galala Reminder Worker (Mohamed Alaam)",
      cron: "Every 2 minutes",
      endpoints: ["/run"],
    });
  },
};
