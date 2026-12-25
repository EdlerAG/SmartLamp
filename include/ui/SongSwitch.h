#pragma once
#include "core/AppState.h"
#include "ui/SongArt.h"

/**
 * Зміна пісні. На екрані й у світлі завжди одна ціла пісня: про нову лампа мовчить, доки не має її обкладинки.
 *
 * Обкладинка наступної з черги завантажується наперед, тому після «Далі» або кінця пісні лампа перемикається одразу,
 * не чекаючи на сервер. Якщо сервер потім назве іншу пісню, вона прийде звичайним шляхом.
 */
namespace SongSwitch {
    constexpr uint32_t WAIT_ART_MS = 4500;     // довше без обкладинки не чекаємо: назва важливіша
    constexpr uint32_t LEFT_MS     = 6000;     // скільки сервер ще може говорити про пісню, з якої ми вже пішли
    constexpr uint32_t PRELOAD_MS  = 6000;     // наступну вантажимо, коли відіграє поява поточної

    inline bool same(const char* a, const char* b) { return strncmp(a, b, sizeof(SpotifyTrackInfo::track_id) - 1) == 0; }

    // Core 0, під state.mux: куди записати новини про пісню id. nullptr: це вчорашні новини
    inline SpotifyTrackInfo* target(AppState& st, const char* id, uint32_t now) {
        if (!id[0]) return &st.spotify;
        if (same(id, st.spotify.track_id)) {
            st.song_in_ms = 0;
            st.song_left[0] = '\0';
            return &st.spotify;
        }
        if (st.song_left[0] && same(id, st.song_left) && now - st.song_left_ms < LEFT_MS) return nullptr;
        if (!st.song_in_ms || !same(id, st.song_in.track_id)) {
            SpotifyTrackInfo fresh = st.spotify;       // кольори лишаються, доки не прийдуть нові
            fresh.title[0] = fresh.artist[0] = '\0';
            fresh.progress_ms = fresh.last_server_progress_ms = fresh.duration_ms = 0;
            fresh.last_sync_millis = now;
            fresh.optimistic_until_ms = 0;
            strncpy(fresh.track_id, id, sizeof(fresh.track_id) - 1);
            fresh.track_id[sizeof(fresh.track_id) - 1] = '\0';
            st.song_in = fresh;
            st.song_in_ms = now ? now : 1;
        }
        return &st.song_in;
    }

    struct Change { bool song = false, art = false; };

    // Core 1, між кадрами. Перемикає пісню, коли для цього все є, і вирішує, яку обкладинку вантажити далі
    inline Change step(AppState& st, SongArt& art, bool visible, uint32_t now) {
        Change done;
        char id[sizeof(SpotifyTrackInfo::track_id)] = "";
        bool own = false, give_up = false;

        portENTER_CRITICAL(&st.mux);
        const SpotifyTrackInfo& sp = st.spotify;
        if (st.song_skip && !sp.isSwitchingOptimistic(now)) st.song_skip = false;
        if (st.song_in_ms) {
            memcpy(id, st.song_in.track_id, sizeof(id));
            give_up = !visible || now - st.song_in_ms > WAIT_ART_MS;
        } else if (visible && st.song_next.track_id[0] && !same(st.song_next.track_id, sp.track_id)) {
            const bool ended = sp.playing && sp.duration_ms > 0 && !sp.isPlayPauseOptimistic(now) &&
                               sp.last_server_progress_ms + (now - sp.last_sync_millis) >= sp.duration_ms + 350;
            if (st.song_skip || ended) {
                memcpy(id, st.song_next.track_id, sizeof(id));
                own = true;
            }
        }
        portEXIT_CRITICAL(&st.mux);

        if (id[0]) {
            done.art = art.take(id);
            if (done.art || (!own && (give_up || st.isSongArtMissing(id, now)))) {
                portENTER_CRITICAL(&st.mux);
                SpotifyTrackInfo& from = own ? st.song_next : st.song_in;
                if (same(id, from.track_id)) {
                    if (own) {
                        memcpy(st.song_left, sp.track_id, sizeof(st.song_left));
                        st.song_left_ms = now;
                        from.playing = true;
                        from.progress_ms = from.last_server_progress_ms = 0;
                        from.last_sync_millis = now;
                    }
                    from.optimistic_until_ms = 0;
                    st.spotify = from;
                    st.song_in_ms = 0;
                    st.song_skip = false;
                    st.song_shown_ms = now;
                    done.song = true;
                }
                portEXIT_CRITICAL(&st.mux);
            }
        } else if (sp.track_id[0]) {
            done.art = art.take(sp.track_id);
        }
        if (done.song || done.art) {
            portENTER_CRITICAL(&st.mux);
            SpotifyTrackInfo& s = st.spotify;
            if (art.shows(sp.track_id)) {
                const uint8_t* c = art.colors();
                s.ambi_r  = c[0]; s.ambi_g  = c[1]; s.ambi_b  = c[2];
                s.ambi2_r = c[3]; s.ambi2_g = c[4]; s.ambi2_b = c[5];
                s.ambi3_r = c[6]; s.ambi3_g = c[7]; s.ambi3_b = c[8];
                s.is_mono = c[9] != 0;
            }
            st.ambi_r  = s.ambi_r;  st.ambi_g  = s.ambi_g;  st.ambi_b  = s.ambi_b;
            st.ambi2_r = s.ambi2_r; st.ambi2_g = s.ambi2_g; st.ambi2_b = s.ambi2_b;
            st.ambi3_r = s.ambi3_r; st.ambi3_g = s.ambi3_g; st.ambi3_b = s.ambi3_b;
            portEXIT_CRITICAL(&st.mux);
        }

        // Спершу пісня, яка от-от з'явиться, потім та, що на екрані, і аж тоді наступна з черги
        char want[sizeof(id)] = "";
        portENTER_CRITICAL(&st.mux);
        if (st.song_in_ms) memcpy(want, st.song_in.track_id, sizeof(want));
        else if ((visible || sp.playing) && !art.shows(sp.track_id)) memcpy(want, sp.track_id, sizeof(want));
        if (!want[0] || st.isSongArtMissing(want, now)) {
            const bool preload = visible && sp.playing && now - st.song_shown_ms > PRELOAD_MS && !same(st.song_next.track_id, sp.track_id);
            memcpy(want, preload ? st.song_next.track_id : "", preload ? sizeof(want) : 1);
        }
        if (art.readyFor(want) || st.isSongArtMissing(want, now)) want[0] = '\0';
        memcpy(st.song_art_wanted, want, sizeof(want));
        portEXIT_CRITICAL(&st.mux);
        return done;
    }
}
