"""Composant CALCUL : mesure du changement, exécuté dans un processus séparé (CC4).

Ce module doit rester importable seul (démarrage « spawn » sous Windows) : il n'importe
ni Tkinter, ni requests, ni les autres composants. numba est importé seulement dans le
moteur numba, au moment de la sélection.

Deux moteurs : NumPy sur CPU (référence, repli) et numba sur GPU (CUDA).
Responsable : Abdoul Razack Zongo. Référence : document « 3.0 Composantes » V2, section 2.4.
"""
from __future__ import annotations

import time
import warnings
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from videosurveillance.messages import (
    Arret, ConfigCalcul, ErreurCalcul, Image, Pret, Reinitialiser, ResultatMesure,
)

HAUTEUR, LARGEUR = 480, 640

# Avertissement de numba-cuda quand une image n'occupe qu'une petite partie de la carte. Il concerne
# seulement la petite image du test de parité : une image de 640 x 480 occupe 1200 blocs.
AVERTISSEMENT_PETITE_GRILLE = r"Grid size \d+ will likely result in GPU under-utilization"


@dataclass
class EtatDetection:
    reference: Optional[np.ndarray] = None               # float32, (480, 640)
    masque_k: Optional[np.ndarray] = None                # bool, (480, 640) : pixels comptés
    seuil_pixel: int = 25
    alpha: float = 0.05
    initialisee: bool = False


class MoteurCalcul(ABC):
    """Interface commune aux moteurs (patron Stratégie)."""

    nom: str = ""

    @abstractmethod
    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        """Lissage 3 x 3, différence, binarisation, comptage dans K, mise à jour de la référence.

        Renvoie le nombre de pixels changés ; met à jour etat.reference sur place.
        """


def _compte_voisins(hauteur: int, largeur: int) -> np.ndarray:
    """Nombre de voisins disponibles dans la fenêtre 3 x 3 de chaque pixel (9, 6 au bord, 4 au coin)."""
    lignes = np.full(hauteur, 3.0, dtype=np.float32)
    colonnes = np.full(largeur, 3.0, dtype=np.float32)
    lignes[[0, -1]] = 2.0
    colonnes[[0, -1]] = 2.0
    return np.outer(lignes, colonnes)


def lisser_3x3(image: np.ndarray, compte: Optional[np.ndarray] = None) -> np.ndarray:
    """Moyenne 3 x 3 en float32 ; sur le bord, moyenne des voisins disponibles (étape 2).

    Filtre séparable : somme sur trois lignes, puis sur trois colonnes, puis division par le
    nombre de voisins réellement présents.
    """
    x = image.astype(np.float32)
    lignes = x.copy()
    lignes[1:, :] += x[:-1, :]
    lignes[:-1, :] += x[1:, :]
    somme = lignes.copy()
    somme[:, 1:] += lignes[:, :-1]
    somme[:, :-1] += lignes[:, 1:]
    if compte is None:
        compte = _compte_voisins(*x.shape)
    return somme / compte


class MoteurNumpy(MoteurCalcul):
    """Moteur CPU en NumPy : version de référence et repli."""

    nom = "numpy"

    def __init__(self) -> None:
        self._compte = _compte_voisins(HAUTEUR, LARGEUR)

    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        compte = self._compte if pixels.shape == self._compte.shape else None
        lissee = lisser_3x3(pixels, compte)                                  # étape 2 : L
        if not etat.initialisee or etat.reference is None:                   # étape 1 : B = L, f = 0
            etat.reference = lissee
            etat.initialisee = True
            return 0
        difference = np.abs(lissee - etat.reference)                         # étape 3 : D = |L - B|
        changes = (difference > etat.seuil_pixel) & etat.masque_k            # étape 4
        nombre = int(np.count_nonzero(changes))
        etat.reference *= (1.0 - etat.alpha)                                 # étape 6, sur place
        etat.reference += np.float32(etat.alpha) * lissee
        return nombre


def charger_cuda() -> Any:
    """Importe numba.cuda. Appelé seulement dans le processus CALCUL, au choix du moteur : le
    processus principal n'importe jamais le module CUDA (section 2.4).

    Peut lever autre chose qu'ImportError : avec le paquet numba-cuda installé sans les
    bibliothèques CUDA de NVIDIA, l'import échoue en cherchant la bibliothèque cudart.
    """
    from numba import cuda
    return cuda


def simulateur_cuda_actif() -> bool:
    """Vrai si le simulateur CUDA de numba est actif (NUMBA_ENABLE_CUDASIM=1) : aucun vrai GPU."""
    try:
        import numba
    except ImportError:
        return False
    return bool(getattr(numba.config, "ENABLE_CUDASIM", False))


# Noms globaux remplis à la création du moteur numba : le noyau doit voir le module CUDA et les
# types numba comme des globales du module (c'est ainsi que le simulateur CUDA les remplace).
cuda: Any = None
float32: Any = None
int32: Any = None
_NOYAU: Any = None                                       # noyau CUDA, compilé à la première utilisation


def _noyau_detection(module_cuda: Any) -> Any:
    """Construit, une seule fois, le noyau qui fusionne les étapes 1 à 6 en une passe sur l'image."""
    global cuda, float32, int32, _NOYAU
    if _NOYAU is not None:
        return _NOYAU
    import numba
    cuda, float32, int32 = module_cuda, numba.float32, numba.int32

    @cuda.jit
    def noyau(image, reference, masque, seuil_pixel, garde, alpha, initialiser, compte):
        """Un fil par pixel. Lissage 3 x 3 (voisins disponibles au bord), puis :
        - initialisation : B = L ;
        - sinon : pixel changé si |L - B| > seuil et dans K, puis B = garde * B + alpha * L,
          avec garde = 1 - alpha calculé sur l'hôte comme pour NumPy.
        Le compte est agrégé dans la mémoire partagée du bloc, puis ajouté au total.
        """
        x, y = cuda.grid(2)
        hauteur, largeur = image.shape
        compte_bloc = cuda.shared.array(1, int32)
        premier_fil = cuda.threadIdx.x == 0 and cuda.threadIdx.y == 0
        if premier_fil:
            compte_bloc[0] = 0
        cuda.syncthreads()                               # tous les fils du bloc, même hors de l'image
        if y < hauteur and x < largeur:
            somme = float32(0.0)
            voisins = float32(0.0)
            for dy in range(-1, 2):
                for dx in range(-1, 2):
                    yy = y + dy
                    xx = x + dx
                    if 0 <= yy < hauteur and 0 <= xx < largeur:
                        somme += float32(image[yy, xx])
                        voisins += float32(1.0)
            lisse = somme / voisins
            if initialiser:
                reference[y, x] = lisse
            else:
                if abs(lisse - reference[y, x]) > seuil_pixel and masque[y, x] != 0:
                    cuda.atomic.add(compte_bloc, 0, 1)
                reference[y, x] = reference[y, x] * garde + alpha * lisse
        cuda.syncthreads()
        if premier_fil and compte_bloc[0] > 0:
            cuda.atomic.add(compte, 0, compte_bloc[0])

    _NOYAU = noyau
    return noyau


class MoteurNumba(MoteurCalcul):
    """Moteur GPU en numba (cible CUDA, paquet numba-cuda).

    La référence et le masque K restent dans la mémoire du GPU d'une image à l'autre : seules
    l'image courante (0,3 Mo) et le compte final transitent. La référence n'est donc pas recopiée
    dans etat.reference ; etat.initialisee indique si elle existe. Le masque n'est recopié sur la
    carte que s'il change (nouvel objet après une ConfigCalcul).
    """

    nom = "numba"
    BLOC = (16, 16)                                      # fils par bloc (x, y)

    def __init__(self, cuda: Any = None) -> None:
        self._cuda = cuda if cuda is not None else charger_cuda()
        self._noyau = _noyau_detection(self._cuda)
        self._forme: Optional[tuple[int, int]] = None
        self._d_image: Any = None
        self._d_reference: Any = None
        self._d_masque: Any = None
        self._d_compte: Any = None
        self._masque_copie: Optional[np.ndarray] = None
        self._zero = np.zeros(1, dtype=np.int32)
        self._mesurer_noyau = not simulateur_cuda_actif()   # le simulateur n'a pas de vraie mesure du temps
        self.derniere_duree_noyau_ms: Optional[float] = None

    def _allouer(self, forme: tuple[int, int]) -> None:
        cuda = self._cuda
        self._d_image = cuda.device_array(forme, dtype=np.uint8)
        self._d_reference = cuda.device_array(forme, dtype=np.float32)
        self._d_masque = cuda.device_array(forme, dtype=np.uint8)
        self._d_compte = cuda.device_array(1, dtype=np.int32)
        self._forme = forme
        self._masque_copie = None

    def compter_changements(self, pixels: np.ndarray, etat: EtatDetection) -> int:
        forme = (int(pixels.shape[0]), int(pixels.shape[1]))
        if forme != self._forme:
            self._allouer(forme)
            etat.initialisee = False                     # pas de référence sur la carte pour cette forme
        if etat.masque_k is not self._masque_copie:
            self._d_masque.copy_to_device(np.ascontiguousarray(etat.masque_k, dtype=np.uint8))
            self._masque_copie = etat.masque_k
        self._d_image.copy_to_device(np.ascontiguousarray(pixels, dtype=np.uint8))
        self._d_compte.copy_to_device(self._zero)
        initialiser = not etat.initialisee
        grille = ((forme[1] + self.BLOC[0] - 1) // self.BLOC[0], (forme[0] + self.BLOC[1] - 1) // self.BLOC[1])
        if self._mesurer_noyau:                          # événements CUDA : durée du noyau seul, sans transferts
            debut, fin = self._cuda.event(), self._cuda.event()
            debut.record()
        self._noyau[grille, self.BLOC](self._d_image, self._d_reference, self._d_masque,
                                       np.float32(etat.seuil_pixel), np.float32(1.0 - etat.alpha),
                                       np.float32(etat.alpha), initialiser, self._d_compte)
        if self._mesurer_noyau:
            fin.record()
            fin.synchronize()
            self.derniere_duree_noyau_ms = float(debut.elapsed_time(fin))
        if initialiser:
            etat.initialisee = True                      # étape 1 : B = L, f = 0
            return 0
        return int(self._d_compte.copy_to_host()[0])


def construire_masque(config: ConfigCalcul) -> np.ndarray:
    """Masque K : vrai dans la zone d'intérêt, faux dans les masques d'exclusion."""
    k = np.zeros((HAUTEUR, LARGEUR), dtype=bool)
    x, y, l, h = config.roi
    k[y:y + h, x:x + l] = True
    for (mx, my, ml, mh) in config.masques:
        k[my:my + mh, mx:mx + ml] = False
    return k


class CalculDetection:
    """Boucle du processus CALCUL."""

    def __init__(self, moteur: MoteurCalcul, config: ConfigCalcul) -> None:
        self.moteur = moteur
        self.etat = EtatDetection()
        self.n_k: int = 0                                    # nombre de pixels comptés (dans K)
        self.configurer(config)

    def configurer(self, config: ConfigCalcul) -> None:
        self.etat.masque_k = construire_masque(config)
        # N_K ne change qu'avec la configuration : on le compte ici, une fois, et non à chaque image.
        self.n_k = int(np.count_nonzero(self.etat.masque_k))
        self.etat.seuil_pixel = config.seuil_pixel
        self.etat.alpha = config.alpha

    def reinitialiser(self) -> None:
        self.etat.initialisee = False

    def traiter(self, image: Image) -> ResultatMesure:
        """Étapes 1 à 7 : mesure f = C / N_K et durée du calcul (en millisecondes)."""
        debut = time.perf_counter()
        nombre = self.moteur.compter_changements(image.pixels, self.etat)
        fraction = nombre / self.n_k if self.n_k > 0 else 0.0
        duree_ms = (time.perf_counter() - debut) * 1000.0
        return ResultatMesure(
            id_image=image.id_image,
            horodatage=image.horodatage,
            fraction_changee=fraction,
            duree_calcul_ms=duree_ms,
            duree_noyau_ms=getattr(self.moteur, "derniere_duree_noyau_ms", None),
        )


def verifier_parite(moteur: MoteurCalcul, forme: tuple[int, int] = (48, 64)) -> Optional[str]:
    """Compare le moteur à NumPy sur une petite suite d'images (section 2.4, troisième vérification).

    Renvoie None si les comptes concordent, sinon la description de l'écart. La tolérance couvre
    les pixels dont la différence est exactement au niveau du seuil (arrondis en float32).
    """
    generateur = np.random.default_rng(0)
    fond = generateur.integers(40, 200, forme).astype(np.uint8)
    objet = fond.copy()
    objet[forme[0] // 4:forme[0] // 2, forme[1] // 4:forme[1] // 2] = 250
    masque = np.zeros(forme, dtype=bool)
    masque[2:-2, 2:-2] = True
    etat_reference = EtatDetection(masque_k=masque)
    etat_teste = EtatDetection(masque_k=masque)
    numpy = MoteurNumpy()
    with warnings.catch_warnings():                      # sinon affiché à chaque Démarrer (labo, 7 déc.)
        warnings.filterwarnings("ignore", message=AVERTISSEMENT_PETITE_GRILLE)
        for image in (fond, objet, fond):
            attendu = numpy.compter_changements(image, etat_reference)
            obtenu = moteur.compter_changements(image, etat_teste)
            if abs(attendu - obtenu) > max(1, attendu // 1000):
                return f"résultat différent de NumPy ({obtenu} pixels changés au lieu de {attendu})"
    return None


def _resume(erreur: BaseException) -> str:
    """Type et première ligne du message, sans les longues traces des bibliothèques CUDA."""
    message = str(erreur).strip().splitlines()[0][:150] if str(erreur).strip() else ""
    return f"{type(erreur).__name__} : {message}" if message else type(erreur).__name__


def choisir_moteur(demande: str) -> tuple[MoteurCalcul, Optional[str]]:
    """Renvoie (moteur, raison_repli) ; raison_repli est None quand le moteur demandé est retenu.

    « numpy » : NumPy directement. « auto » ou « numba » : trois vérifications, et la première qui
    échoue entraîne le repli sur NumPy (jamais un échec : HYP4) :
    1. import du module CUDA de numba ;
    2. présence d'une carte NVIDIA compatible et de son pilote ;
    3. même résultat que NumPy sur une petite suite d'images.
    Le simulateur CUDA (tests sans GPU) entraîne aussi le repli : il n'y a pas de vrai GPU, et il
    serait beaucoup trop lent sur une image de 640 x 480.
    """
    if demande == "numpy":
        return MoteurNumpy(), None
    try:
        cuda = charger_cuda()
    except Exception as erreur:                          # paquet absent, bibliothèques CUDA introuvables
        return MoteurNumpy(), f"module CUDA de numba indisponible ({_resume(erreur)})"
    if simulateur_cuda_actif():
        return MoteurNumpy(), "simulateur CUDA actif : aucun vrai GPU utilisé"
    try:
        disponible = bool(cuda.is_available())
    except Exception:
        disponible = False
    if not disponible:
        return MoteurNumpy(), "aucune carte NVIDIA compatible détectée"
    try:
        moteur = MoteurNumba(cuda)
        ecart = verifier_parite(moteur)
    except Exception as erreur:                          # compilation, pilote, mémoire de la carte
        return MoteurNumpy(), f"test du moteur numba échoué ({_resume(erreur)})"
    if ecart is not None:
        return MoteurNumpy(), f"test du moteur numba échoué : {ecart}"
    return moteur, None


def chauffer(moteur: MoteurCalcul) -> None:
    """Fait tourner le moteur sur deux images factices, avec un état à part (section 2.4, étape 4).

    Pour numba, le premier appel déclenche la compilation du noyau : on la fait ici, avant Pret,
    pour qu'elle ne compte dans aucun cycle (ENF-P1). Pour NumPy, cela ne coûte que quelques
    millisecondes. L'état réel (référence, masque) n'est pas touché.
    """
    etat = EtatDetection(masque_k=np.ones((HAUTEUR, LARGEUR), dtype=bool))
    image = np.zeros((HAUTEUR, LARGEUR), dtype=np.uint8)
    moteur.compter_changements(image, etat)                  # 1re image : initialisation
    moteur.compter_changements(image, etat)                  # 2e image : chemin complet


def verifier_pixels(pixels: object) -> Optional[str]:
    """Renvoie None si l'image a le format attendu, sinon la description du problème (tableau 23)."""
    if not isinstance(pixels, np.ndarray):
        return f"image ignorée : un tableau NumPy était attendu, reçu {type(pixels).__name__}"
    if pixels.dtype != np.uint8 or pixels.shape != (HAUTEUR, LARGEUR):
        return (f"image ignorée : uint8 de forme ({HAUTEUR}, {LARGEUR}) attendu, "
                f"reçu {pixels.dtype} de forme {pixels.shape}")
    return None


def executer(taches, resultats, moteur: str, config: ConfigCalcul) -> None:
    """Point d'entrée du processus CALCUL (cible de multiprocessing.Process).

    Déroulement (section 2.4) : choix du moteur, chauffe, envoi de Pret, puis traitement des
    messages de la file des tâches, un à la fois, jusqu'au message Arret.

    Aucune exception ne sort de cette fonction : chaque problème est renvoyé à MAIN sous la
    forme d'une ErreurCalcul (tableau 23), car CALCUL ne journalise rien lui-même.
    """
    # 1. Démarrage. Si le démarrage échoue, MAIN reçoit une ErreurCalcul au lieu de Pret.
    try:
        moteur_retenu, raison_repli = choisir_moteur(moteur)
        chauffer(moteur_retenu)
        calcul = CalculDetection(moteur_retenu, config)
    except Exception as erreur:  # tout échec doit être signalé à MAIN
        resultats.put(ErreurCalcul(None, f"démarrage de CALCUL impossible : {erreur!r}"))
        return
    resultats.put(Pret(moteur=moteur_retenu.nom, raison_repli=raison_repli))

    # 2. Boucle : un message à la fois, jusqu'à Arret.
    while True:
        message = taches.get()
        if isinstance(message, Arret):
            return
        if isinstance(message, Image):
            _traiter_image(calcul, message, resultats)
        elif isinstance(message, ConfigCalcul):
            _appliquer_config(calcul, message, resultats)
        elif isinstance(message, Reinitialiser):
            calcul.reinitialiser()
        else:
            resultats.put(ErreurCalcul(None, f"message inconnu ignoré : {type(message).__name__}"))


def _appliquer_config(calcul: CalculDetection, config: ConfigCalcul, resultats) -> None:
    """Config : nouveau masque K et nouveaux paramètres, sans effacer la référence."""
    try:
        calcul.configurer(config)
    except Exception as erreur:
        resultats.put(ErreurCalcul(None, f"configuration refusée : {erreur!r}"))
        return
    if calcul.n_k == 0:
        resultats.put(ErreurCalcul(None, "configuration invalide : la zone d'intérêt ne compte aucun pixel"))


def _traiter_image(calcul: CalculDetection, image: Image, resultats) -> None:
    """Image : une mesure, ou une ErreurCalcul si l'image ou la configuration ne convient pas."""
    probleme = verifier_pixels(image.pixels)
    if probleme is not None:
        resultats.put(ErreurCalcul(image.id_image, probleme))
        return
    if calcul.n_k == 0:                                      # la fraction n'est pas calculée
        resultats.put(ErreurCalcul(image.id_image, "zone d'intérêt vide : aucune mesure"))
        return
    try:
        resultats.put(calcul.traiter(image))
    except Exception as erreur:
        if calcul.moteur.nom == MoteurNumpy.nom:
            resultats.put(ErreurCalcul(image.id_image, f"calcul impossible : {erreur!r}"))
            return
        # Moteur numba défaillant en cours de session : repli sur NumPy pour le reste de la
        # session. La référence était dans la mémoire du GPU : on repart de l'image suivante.
        calcul.moteur = MoteurNumpy()
        calcul.reinitialiser()
        resultats.put(ErreurCalcul(
            image.id_image, f"moteur numba défaillant ({erreur!r}) : repli sur NumPy, référence réinitialisée"))
        # Nouveau Pret : MAIN met à jour le moteur affiché (MoteurRetenu) sans attendre un redémarrage.
        resultats.put(Pret(moteur=MoteurNumpy.nom, raison_repli=f"moteur numba défaillant en cours de session "
                                                                f"({_resume(erreur)})"))
