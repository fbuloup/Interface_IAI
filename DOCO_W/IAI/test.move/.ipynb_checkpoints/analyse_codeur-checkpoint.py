#!/usr/bin/env python3
"""
Analyse des signaux codeur (feedback A/B/Z) d'un SCON-CB enregistrés par l'ADwin.

Fichiers attendus : A.samples, B.samples, Z.samples
  - float32 little-endian, valeurs 0.0 / 1.0, un échantillon par période d'acquisition.

Exemples :
  python analyse_codeur.py test.move.zip --mode move --cmd-start 0.1 --cmd-freq 10000 --cmd-duree 2
  python analyse_codeur.py test.home.zip --mode home
  python analyse_codeur.py dossier_avec_samples --fs 24000 --um-par-compte 10

Dépendances : numpy, matplotlib
"""
import argparse
import io
import os
import zipfile

import numpy as np

# Couleurs des graphiques
C_SERIE, C_TEXTE, C_TEXTE2, C_GRILLE = "#257de0", "#191919", "#666666", "#e6e6e6"


# ----------------------------------------------------------------------------
# Lecture
# ----------------------------------------------------------------------------
def lire_voies(source):
    """Lit A, B, Z depuis un .zip ou un dossier. Renvoie trois tableaux d'entiers 0/1."""
    def depuis_octets(b):
        return (np.frombuffer(b, dtype="<f4") > 0.5).astype(np.int8)

    voies = {}
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            for nom in z.namelist():
                base = os.path.basename(nom)
                if base in ("A.samples", "B.samples", "Z.samples"):
                    voies[base[0]] = depuis_octets(z.read(nom))
    else:
        for v in "ABZ":
            with open(os.path.join(source, f"{v}.samples"), "rb") as f:
                voies[v] = depuis_octets(f.read())
    manquantes = set("ABZ") - set(voies)
    if manquantes:
        raise SystemExit(f"Fichier(s) manquant(s) : {sorted(manquantes)}")
    n = min(len(voies[v]) for v in "ABZ")
    return voies["A"][:n], voies["B"][:n], voies["Z"][:n]


# ----------------------------------------------------------------------------
# Décodage de la quadrature
# ----------------------------------------------------------------------------
# État = 2*A + B. Séquence avant : 00 -> 01 -> 11 -> 10 -> 00 (soit 0,1,3,2).
# Table [ancien état, nouvel état] -> +1, -1, 0 (pas de changement), ou 99 (illégal).
_TABLE = np.array([
    #  0   1   2   3     <- nouvel état
    [  0, +1, -1, 99],   # ancien 0 (00)
    [ -1,  0, 99, +1],   # ancien 1 (01)
    [ +1, 99,  0, -1],   # ancien 2 (10)
    [ 99, -1, +1,  0],   # ancien 3 (11)
])


def decoder_quadrature(A, B):
    """Renvoie (position en comptes, pas à chaque échantillon, indices des transitions illégales)."""
    etat = 2 * A.astype(int) + B.astype(int)
    pas = np.zeros(len(etat), dtype=int)
    pas[1:] = _TABLE[etat[:-1], etat[1:]]
    illegales = np.flatnonzero(pas == 99)
    pas[illegales] = 0                      # une transition illégale = compte perdu
    return np.cumsum(pas), pas, illegales


def fronts(s):
    """Indices des changements d'état d'un signal 0/1."""
    return np.flatnonzero(np.diff(s) != 0) + 1


def largeurs_niveaux(s):
    """Durées (en échantillons) des niveaux successifs d'un signal 0/1."""
    e = fronts(s)
    return np.diff(e)


def moyenne_glissante(x, n):
    return np.convolve(x, np.ones(n) / n, mode="same")


# ----------------------------------------------------------------------------
# Analyses
# ----------------------------------------------------------------------------
def analyse_generale(A, B, Z, fs, um):
    t = np.arange(len(A)) / fs
    pos, pas, illegales = decoder_quadrature(A, B)
    x = pos * um / 1000.0                                  # mm
    print("=== Général ===")
    print(f"Échantillons : {len(A)}  durée : {len(A)/fs:.4f} s  fs : {fs:.0f} Hz")
    print(f"Compte net : {pos[-1]}  -> {x[-1]:.3f} mm   (min {pos.min()}, max {pos.max()})")
    print(f"Pas + : {np.sum(pas > 0)}   pas - : {np.sum(pas < 0)}")
    simult = np.count_nonzero((np.diff(A) != 0) & (np.diff(B) != 0))
    print(f"Transitions illégales : {len(illegales)}   changements simultanés A et B : {simult}")
    for nom, s in (("A", A), ("B", B), ("Z", Z)):
        w = largeurs_niveaux(s)
        if len(w):
            print(f"Voie {nom} : {len(fronts(s))} fronts, niveau le plus court {w.min()} éch."
                  f" ({w.min()/fs*1e6:.0f} µs), niveaux d'1 échantillon : {np.sum(w <= 1)}")
    e = np.flatnonzero(pas != 0)
    if len(e) > 1:
        dd = np.diff(e)
        print(f"Écart minimal entre deux comptes : {dd.min()} éch. ; "
              f"nombre d'écarts d'1 échantillon : {np.sum(dd == 1)}")
    return t, pos, pas, x


def vitesse(x, fs, fenetre_s):
    n = max(1, int(round(fenetre_s * fs)))
    return moyenne_glissante(np.r_[0.0, np.diff(x)], n) * fs        # mm/s


def analyse_z(Z, pos, fs, comptes_par_tour):
    print("=== Top zéro Z ===")
    e = fronts(Z)
    montants = e[Z[e] == 1]
    descendants = e[Z[e] == 0]
    if len(montants) == 0:
        print("Aucun top Z.")
        return
    n = min(len(montants), len(descendants))
    larg = (descendants[:n] - montants[:n]) if n and descendants[0] > montants[0] else None
    print(f"Nombre d'impulsions Z : {len(montants)}")
    for i, r in enumerate(montants):
        w = f"{larg[i]/fs*1000:.2f} ms" if larg is not None and i < len(larg) else "?"
        modulo = pos[r] % comptes_par_tour
        print(f"  t={r/fs:8.4f} s  position={pos[r]:7d}  largeur={w:>9}  position modulo tour={modulo}")
    # Parasites : impulsions très courtes ou hors de la grille d'un tour
    if larg is not None:
        courtes = montants[:len(larg)][larg <= 2]
        if len(courtes):
            print(f"  -> {len(courtes)} impulsion(s) de 2 échantillons ou moins : "
                  f"probablement des parasites, à t = {np.round(courtes/fs, 4)}")
    ecarts = np.diff(pos[montants])
    print(f"  Écarts de position entre tops successifs : {ecarts}")


def bruit_arret(pos, t, debut, fin, nom):
    m = (t >= debut) & (t < fin)
    if not np.any(m):
        return
    valeurs, nb = np.unique(pos[m], return_counts=True)
    print(f"À l'arrêt ({nom}, {debut:.3f}-{fin:.3f} s) : valeurs {dict(zip(valeurs.tolist(), nb.tolist()))}")


def analyse_move(t, pos, x, fs, um, cmd_start, cmd_freq, cmd_duree):
    print("=== Mouvement (mode move) ===")
    sens = np.sign(pos[-1]) or 1
    xs = sens * x                                         # déplacement positif
    v = vitesse(xs, fs, 0.010)

    seuil = 3
    debut = np.flatnonzero(np.abs(pos - pos[0]) > seuil)
    if len(debut):
        print(f"Premier mouvement (> {seuil} comptes) : {debut[0]/fs*1000:.1f} ms")
    reg = (t > cmd_start + 0.3) & (t < cmd_start + cmd_duree - 0.05)
    if np.any(reg):
        pente, ordonnee = np.polyfit(t[reg], xs[reg], 1)
        print(f"Vitesse en régime établi : {pente:.3f} mm/s "
              f"(écart-type sur 10 ms : {v[reg].std():.2f} mm/s)")
        t0 = -ordonnee / pente
        retard = t0 - cmd_start
        print(f"Retard apparent : {retard*1000:.1f} ms -> écart de poursuite "
              f"{retard*pente:.3f} mm à {pente:.1f} mm/s")

    # Modèle : retard pur + suivi du premier ordre (gain de position Kp)
    v_cmd = cmd_freq * um / 1000.0                       # mm/s
    def modele(td, kp):
        cmd = np.clip(t - cmd_start - td, 0, cmd_duree) * v_cmd
        y = np.empty_like(cmd)
        a = np.exp(-kp / fs)
        acc = 0.0
        for i, c in enumerate(cmd):                       # dx/dt = Kp (cmd - x)
            acc = c + (acc - c) * a
            y[i] = acc
        return y
    sous = slice(None, None, 4)                           # sous-échantillonnage pour aller vite
    meilleur = None
    for td in np.arange(0.0, 0.020, 0.001):
        for kp in np.arange(15, 60, 1.0):
            err = np.sqrt(np.mean((modele(td, kp)[sous] - xs[sous]) ** 2))
            if meilleur is None or err < meilleur[0]:
                meilleur = (err, td, kp)
    err, td, kp = meilleur
    print(f"Modèle : retard pur {td*1000:.1f} ms, Kp {kp:.1f} 1/s "
          f"(constante de temps {1000/kp:.1f} ms), erreur RMS {err*1000:.1f} µm")

    # Arrivée
    final = xs[-1]
    fin_cmd = cmd_start + cmd_duree
    for seuil_mm in (0.10, 0.01):
        ok = np.flatnonzero((t > fin_cmd) & (np.abs(final - xs) <= seuil_mm))
        if len(ok):
            print(f"Reste à parcourir <= {seuil_mm:.2f} mm à t = {ok[0]/fs:.3f} s "
                  f"({(ok[0]/fs - fin_cmd)*1000:.0f} ms après la fin de la consigne)")

    # Accélération (vitesse sur 10 ms, différence sur 10 ms)
    n = int(0.010 * fs)
    acc = (v[n:] - v[:-n]) / 0.010 / 1000.0              # m/s²
    print(f"Accélération max ≈ {acc.max():.2f} m/s² ({acc.max()/9.81:.2f} G), "
          f"décélération max ≈ {acc.min():.2f} m/s²")

    bruit_arret(pos, t, 0, cmd_start, "avant mouvement")
    bruit_arret(pos, t, fin_cmd + 0.3, t[-1] + 1, "après mouvement")
    return xs, v, td, kp, v_cmd


def analyse_home(t, pos, x, fs):
    print("=== Retour à l'origine (mode home) ===")
    sens = np.sign(pos[np.argmax(np.abs(pos))]) or 1
    xs = sens * x
    v = vitesse(xs, fs, 0.020)
    i_max = int(np.argmax(xs))
    print(f"Butée mécanique atteinte à t = {t[i_max]:.3f} s, déplacement {xs[i_max]:.3f} mm")
    proche = np.flatnonzero(np.abs(pos - pos[i_max]) <= 1)
    print(f"Appui contre la butée de {proche[0]/fs:.3f} s à {proche[-1]/fs:.3f} s "
          f"({(proche[-1]-proche[0])/fs:.3f} s)")
    approche = (t > 1.0) & (t < t[i_max] - 0.3)
    if np.any(approche):
        print(f"Vitesse d'approche : {v[approche].mean():.2f} mm/s (écart-type {v[approche].std():.2f})")
    final = xs[-1]
    hors = np.flatnonzero(np.abs(xs - final) > 0.02)
    print(f"Position finale : {final:.3f} mm, stable à 20 µm près à partir de t = {hors[-1]/fs:.3f} s")
    print(f"Distance butée -> origine : {xs[i_max]-final:.3f} mm")
    bruit_arret(pos, t, proche[0]/fs + 0.05, proche[-1]/fs - 0.05, "à la butée")
    bruit_arret(pos, t, hors[-1]/fs + 0.05, t[-1] + 1, "à l'origine")
    return xs, v, i_max


# ----------------------------------------------------------------------------
# Graphiques
# ----------------------------------------------------------------------------
def _style(ax, titre, ylabel):
    ax.grid(axis="y", color=C_GRILLE, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.set_title(titre, loc="left", color=C_TEXTE, fontsize=10)
    ax.set_ylabel(ylabel)


def graphique(t, xs, v, Z, sortie, titre, ecart=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": "#bbbbbb", "axes.labelcolor": C_TEXTE2,
                         "xtick.color": C_TEXTE2, "ytick.color": C_TEXTE2})
    n = 4 if ecart is not None else 3
    fig, ax = plt.subplots(n, 1, figsize=(9, 2.3 * n + 1), sharex=True,
                           gridspec_kw={"height_ratios": [3, 3] + ([3] if ecart is not None else []) + [1.3]})
    ax[0].plot(t, xs, color=C_SERIE, lw=2); _style(ax[0], titre, "Position (mm)")
    ax[1].plot(t, v, color=C_SERIE, lw=2); _style(ax[1], "Vitesse", "Vitesse (mm/s)")
    k = 2
    if ecart is not None:
        ax[2].plot(t, ecart, color=C_SERIE, lw=2)
        _style(ax[2], "Écart de poursuite (consigne − position)", "Écart (mm)")
        k = 3
    ax[k].step(t, Z, color=C_SERIE, lw=1.2, where="post")
    _style(ax[k], "Top zéro Z", "Z"); ax[k].set_yticks([0, 1]); ax[k].set_xlabel("Temps (s)")
    fig.tight_layout()
    fig.savefig(sortie, dpi=130)
    print(f"Graphique enregistré : {sortie}")


# ----------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="fichier .zip ou dossier contenant A.samples, B.samples, Z.samples")
    p.add_argument("--mode", choices=("move", "home", "general"), default="general")
    p.add_argument("--fs", type=float, default=24000.0, help="fréquence d'échantillonnage (Hz)")
    p.add_argument("--um-par-compte", type=float, default=10.0, help="distance par compte (µm)")
    p.add_argument("--comptes-par-tour", type=int, default=2400, help="comptes par tour moteur (pas / distance par compte)")
    p.add_argument("--cmd-start", type=float, default=0.1, help="début de la consigne (s), mode move")
    p.add_argument("--cmd-freq", type=float, default=10000.0, help="fréquence des impulsions de commande (Hz), mode move")
    p.add_argument("--cmd-duree", type=float, default=2.0, help="durée de la consigne (s), mode move")
    p.add_argument("--png", default=None, help="fichier PNG de sortie (facultatif)")
    a = p.parse_args()

    A, B, Z = lire_voies(a.source)
    t, pos, pas, x = analyse_generale(A, B, Z, a.fs, a.um_par_compte)
    analyse_z(Z, pos, a.fs, a.comptes_par_tour)

    if a.mode == "move":
        xs, v, td, kp, v_cmd = analyse_move(t, pos, x, a.fs, a.um_par_compte,
                                            a.cmd_start, a.cmd_freq, a.cmd_duree)
        if a.png:
            cmd = np.clip(t - a.cmd_start, 0, a.cmd_duree) * v_cmd
            graphique(t, xs, v, Z, a.png, "Position mesurée (mouvement)", ecart=cmd - xs)
    elif a.mode == "home":
        xs, v, _ = analyse_home(t, pos, x, a.fs)
        if a.png:
            graphique(t, xs, v, Z, a.png, "Position mesurée (retour à l'origine)")
    elif a.png:
        graphique(t, x, vitesse(x, a.fs, 0.010), Z, a.png, "Position mesurée")


if __name__ == "__main__":
    main()
